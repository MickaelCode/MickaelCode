"""
Management command to upload a locally verified private lead magnet ZIP
(e.g. private_storage/lead_magnets/nextjs-studio-starter.zip) to the private Cloudflare R2 bucket.
"""

import zipfile
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from marketing.lead_magnets import (
    get_lead_magnet_config,
    get_r2_config,
    get_r2_object_metadata,
    resolve_local_archive_path,
    upload_file_to_r2,
)


class Command(BaseCommand):
    help = "Envoie l'archive ZIP privée vérifiée d'un lead magnet vers le bucket privé Cloudflare R2."

    def add_arguments(self, parser):
        parser.add_argument(
            "--slug",
            type=str,
            default="nextjs-studio-starter",
            help="Identifiant du lead magnet (défaut: nextjs-studio-starter)",
        )
        parser.add_argument(
            "--file",
            type=str,
            default="",
            help="Chemin explicite vers le fichier .zip local (optionnel)",
        )

    def handle(self, *args, **options):
        slug = options["slug"]
        cfg = get_lead_magnet_config(slug)
        if not cfg:
            raise CommandError(f"Slug de lead magnet inconnu : {slug}")

        r2_cfg = get_r2_config()
        if not r2_cfg:
            raise CommandError(
                "Configuration Cloudflare R2 incomplète. Vérifiez R2_ACCOUNT_ID, "
                "R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME et R2_ENDPOINT."
            )

        if options["file"]:
            archive_path = Path(options["file"]).resolve()
        else:
            archive_path = resolve_local_archive_path(slug)

        if not archive_path or not archive_path.is_file():
            raise CommandError(
                f"Archive locale introuvable pour '{slug}'. "
                "Générez-la d'abord avec 'python manage.py build_lead_magnet_zip <source_dir>'."
            )

        if not zipfile.is_zipfile(archive_path):
            raise CommandError(f"Le fichier n'est pas une archive ZIP valide : {archive_path}")

        with zipfile.ZipFile(archive_path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                raise CommandError(f"Archive ZIP corrompue ({bad}).")

        if not upload_file_to_r2(slug, archive_path):
            raise CommandError("Échec de l'envoi vers le bucket privé Cloudflare R2.")

        key, size_bytes = get_r2_object_metadata(slug)
        if not key:
            raise CommandError("Upload terminé mais vérification head_object échouée sur Cloudflare R2.")

        size_mb = (size_bytes or 0) / (1024 * 1024)
        self.stdout.write(
            self.style.SUCCESS(
                f"Archive synchronisée sur le bucket privé R2 '{r2_cfg['bucket']}' "
                f"(clé='{key}', taille={size_mb:.2f} Mo)."
            )
        )
