"""
Management command to cleanly package and verify a lead magnet source folder
into a private ZIP archive (e.g., nextjs-studio-starter.zip).

Strictly excludes node_modules, .git, .env secrets, build caches, and private keys,
verifies archive integrity with zipfile.testzip(), and warns if LICENSE is missing.
"""

import os
import zipfile
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from marketing.lead_magnets import get_lead_magnet_config, get_private_lead_magnets_dir

EXCLUDED_DIRS = {
    "node_modules",
    ".git",
    ".next",
    ".turbo",
    ".vercel",
    ".cache",
    "dist",
    "build",
    "out",
    "coverage",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
    ".idea",
    ".vscode",
}

EXCLUDED_FILE_NAMES = {
    ".env",
    ".env.local",
    ".env.development",
    ".env.development.local",
    ".env.production",
    ".env.production.local",
    ".env.test",
    ".env.test.local",
    ".DS_Store",
    "Thumbs.db",
    "db.sqlite3",
}

EXCLUDED_EXTENSIONS = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".crt",
    ".log",
    ".pyc",
    ".pyo",
    ".swp",
    ".swo",
    ".tsbuildinfo",
}


class Command(BaseCommand):
    help = "Package et vérifie un dossier source en archive ZIP privée pour un lead magnet."

    def add_arguments(self, parser):
        parser.add_argument(
            "source_dir",
            type=str,
            help="Chemin du dossier source à archiver (ex: ./nextjs-studio-starter)",
        )
        parser.add_argument(
            "--slug",
            type=str,
            default="nextjs-studio-starter",
            help="Identifiant du lead magnet dans LEAD_MAGNET_REGISTRY (défaut: nextjs-studio-starter)",
        )

    def handle(self, *args, **options):
        slug = options["slug"]
        cfg = get_lead_magnet_config(slug)
        if not cfg:
            raise CommandError(f"Slug de lead magnet inconnu : {slug}")

        source_path = Path(options["source_dir"]).resolve()
        if not source_path.is_dir():
            raise CommandError(f"Le dossier source n'existe pas : {source_path}")

        if not (source_path / "package.json").is_file():
            raise CommandError(
                f"Le dossier {source_path} ne contient pas de package.json. "
                "Vérifiez qu'il s'agit bien d'un projet Next.js complet."
            )

        if not any((source_path / name).is_file() for name in ("LICENSE", "LICENSE.md", "LICENSE.txt")):
            self.stdout.write(
                self.style.WARNING(
                    "AVERTISSEMENT : aucun fichier LICENSE détecté à la racine du projet. "
                    "Vérifiez les droits de redistribution avant toute mise en ligne."
                )
            )

        dest_dir = get_private_lead_magnets_dir()
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_zip = dest_dir / cfg["filename"]
        tmp_zip = dest_dir / f".{cfg['filename']}.tmp"

        root_folder_name = slug
        added_count = 0

        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                for current_root, dirnames, filenames in os.walk(source_path):
                    # Prune excluded directories in-place
                    dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
                    current_path = Path(current_root)

                    for filename in sorted(filenames):
                        if filename in EXCLUDED_FILE_NAMES:
                            continue
                        if filename.startswith(".env.") and filename != ".env.example":
                            continue
                        file_path = current_path / filename
                        if file_path.suffix.lower() in EXCLUDED_EXTENSIONS:
                            continue

                        rel_path = file_path.relative_to(source_path)
                        arcname = f"{root_folder_name}/{rel_path.as_posix()}"
                        zf.write(file_path, arcname=arcname)
                        added_count += 1

            # Verify archive integrity before swapping into place
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                bad_file = zf.testzip()
                if bad_file is not None:
                    raise CommandError(f"Archive corrompue détectée sur le fichier : {bad_file}")

            tmp_zip.replace(dest_zip)
        except Exception:
            if tmp_zip.exists():
                tmp_zip.unlink()
            raise

        size_kb = dest_zip.stat().st_size / 1024
        self.stdout.write(
            self.style.SUCCESS(
                f"Archive générée et vérifiée : {dest_zip} ({added_count} fichiers, {size_kb:.1f} Ko)."
            )
        )
