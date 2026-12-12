"""
Idempotent media audit and migration management command for MickaelCode.

Usage:
    python manage.py audit_and_migrate_media
    python manage.py audit_and_migrate_media --migrate-from media --match-basename --dry-run
    python manage.py audit_and_migrate_media --migrate-from media --match-basename
"""

from pathlib import Path
from django.core.files import File
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

from accounts.models import User
from blog.models import Post
from core.models import PortfolioProject
from core.storage import get_media_storage_status
from courses.models import Course


def _collect_media_references():
    """
    Returns a list of dicts describing every media file referenced by public models.
    Does NOT touch private lead magnet storage or modify any database records.
    """
    references = []

    for post in Post.objects.all().order_by("id"):
        if post.cover_image and post.cover_image.name:
            references.append({
                "model": "blog.Post",
                "object_id": post.pk,
                "label": post.title,
                "field": "cover_image",
                "path": post.cover_image.name,
            })
        if post.social_image and post.social_image.name:
            references.append({
                "model": "blog.Post",
                "object_id": post.pk,
                "label": post.title,
                "field": "social_image",
                "path": post.social_image.name,
            })
        for rel_path in post.extract_markdown_media_paths():
            references.append({
                "model": "blog.Post",
                "object_id": post.pk,
                "label": post.title,
                "field": "content_markdown",
                "path": rel_path,
            })

    for course in Course.objects.all().order_by("id"):
        if course.cover_image and course.cover_image.name:
            references.append({
                "model": "courses.Course",
                "object_id": course.pk,
                "label": course.title,
                "field": "cover_image",
                "path": course.cover_image.name,
            })

    for project in PortfolioProject.objects.all().order_by("id"):
        if project.image and project.image.name:
            references.append({
                "model": "core.PortfolioProject",
                "object_id": project.pk,
                "label": project.title,
                "field": "image",
                "path": project.image.name,
            })

    for user in User.objects.exclude(avatar="").order_by("id"):
        if user.avatar and user.avatar.name:
            references.append({
                "model": "accounts.User",
                "object_id": user.pk,
                "label": user.username,
                "field": "avatar",
                "path": user.avatar.name,
            })

    return references


def _find_local_source(base_dir: Path, rel_path: str, match_basename: bool) -> tuple[Path | None, str | None]:
    """
    Locates a source file inside base_dir.
    Returns (Path, None) on unique match, or (None, reason) if not found or ambiguous.
    """
    normalized = rel_path.lstrip("/\\")
    exact_path = (base_dir / normalized).resolve()
    try:
        exact_path.relative_to(base_dir.resolve())
    except ValueError:
        return None, "chemin hors du répertoire source"

    if exact_path.is_file():
        return exact_path, None

    if not match_basename:
        return None, "fichier introuvable au chemin exact"

    target_name = Path(normalized).name
    matches = [p for p in base_dir.rglob("*") if p.is_file() and p.name == target_name]
    if not matches:
        lower_name = target_name.lower()
        matches = [p for p in base_dir.rglob("*") if p.is_file() and p.name.lower() == lower_name]

    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, f"correspondance ambiguë ({len(matches)} fichiers nommés '{target_name}')"
    return None, f"aucun fichier local correspondant à '{target_name}'"


class Command(BaseCommand):
    help = (
        "Audite l'existence des fichiers médias référencés en base et permet de les "
        "migrer de manière idempotente vers le stockage actif (ex. Cloudflare R2) "
        "sans supprimer les fichiers sources ni modifier la base de données."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--migrate-from",
            dest="migrate_from",
            default="",
            help="Répertoire local contenant les fichiers médias sources à envoyer vers le stockage actif.",
        )
        parser.add_argument(
            "--match-basename",
            action="store_true",
            help=(
                "Si un fichier manque au chemin exact (ex: blog/2026/12/photo.jpg), "
                "recherche une correspondance unique par nom de fichier dans --migrate-from."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Simule la migration sans écrire dans le stockage cible.",
        )

    def handle(self, *args, **options):
        status = get_media_storage_status()
        migrate_from = (options.get("migrate_from") or "").strip()
        match_basename = bool(options.get("match_basename"))
        dry_run = bool(options.get("dry_run"))

        source_dir = None
        if migrate_from:
            source_dir = Path(migrate_from).resolve()
            if not source_dir.is_dir():
                raise CommandError(f"Le répertoire source '{migrate_from}' n'existe pas.")

        self.stdout.write("=== Audit du stockage des médias MickaelCode ===")
        self.stdout.write(f"Backend actif : {status['backend']}")
        self.stdout.write(f"Persistant    : {'Oui' if status['persistent'] else 'Non (attention au redéploiement)'}")
        if status.get("bucket"):
            self.stdout.write(f"Bucket R2     : {status['bucket']}")
        elif status.get("media_root"):
            self.stdout.write(f"MEDIA_ROOT    : {status['media_root']}")
        self.stdout.write(f"MEDIA_URL     : {status['media_url']}")
        self.stdout.write("")

        references = _collect_media_references()
        if not references:
            self.stdout.write("Aucune référence média trouvée dans la base de données.")
            return

        total = len(references)
        ok_count = 0
        missing_count = 0
        migrated_count = 0
        failed_count = 0
        uploaded_paths = set()

        for ref in references:
            path = ref["path"]
            try:
                exists = path in uploaded_paths or bool(default_storage.exists(path))
            except Exception as exc:
                exists = False
                self.stderr.write(f"[ERREUR] Vérification impossible pour '{path}': {exc}")

            try:
                url = default_storage.url(path)
            except Exception:
                url = "(URL indisponible)"

            if exists:
                ok_count += 1
                self.stdout.write(
                    f"[OK] {ref['model']}#{ref['object_id']} ({ref['field']}) -> {path} | {url}"
                )
                continue

            missing_count += 1
            self.stdout.write(
                self.style.WARNING(
                    f"[MANQUANT] {ref['model']}#{ref['object_id']} '{ref['label']}' ({ref['field']}) -> {path}"
                )
            )

            if not source_dir:
                continue

            local_file, reason = _find_local_source(source_dir, path, match_basename=match_basename)
            if not local_file:
                failed_count += 1
                self.stdout.write(f"  -> Non récupérable : {reason}")
                continue

            if dry_run:
                self.stdout.write(f"  -> [DRY-RUN] Enverrait '{local_file}' vers '{path}'")
                continue

            try:
                with local_file.open("rb") as fh:
                    saved_name = default_storage.save(path, File(fh))
                verified = bool(default_storage.exists(saved_name))
                if verified and saved_name == path:
                    uploaded_paths.add(path)
                    migrated_count += 1
                    self.stdout.write(
                        self.style.SUCCESS(f"  -> [MIGRÉ] '{local_file.name}' enregistré sous '{saved_name}' (vérifié)")
                    )
                else:
                    failed_count += 1
                    self.stderr.write(
                        f"  -> [ERREUR] Nom enregistré inattendu ('{saved_name}' != '{path}') ou vérification échouée."
                    )
            except Exception as exc:
                failed_count += 1
                self.stderr.write(f"  -> [ERREUR] Échec de l'envoi vers '{path}': {exc}")

        self.stdout.write("")
        self.stdout.write("=== Résumé ===")
        self.stdout.write(f"Références vérifiées : {total}")
        self.stdout.write(f"Présentes            : {ok_count}")
        self.stdout.write(f"Manquantes           : {missing_count}")
        if source_dir:
            self.stdout.write(f"Migrées              : {migrated_count}")
            self.stdout.write(f"Non récupérées       : {failed_count}")
