"""
Lead Magnet registry, private storage resolution, ZIP integrity validation,
optional Cloudflare R2 signed URL delivery, and transactional email dispatch.
"""

import logging
import re
import zipfile
from pathlib import Path
from django.conf import settings
from django.core.mail import EmailMessage
from django.urls import reverse

logger = logging.getLogger(__name__)

# Strict server-side allowlist: clients can NEVER pass arbitrary paths or filenames.
LEAD_MAGNET_REGISTRY = {
    "nextjs-studio-starter": {
        "slug": "nextjs-studio-starter",
        "title": "Starter Kit Next.js — NOVA Studio",
        "filename": "nextjs-studio-starter.zip",
        "r2_key": "private/lead-magnets/nextjs-studio-starter.zip",
        "content_type": "application/zip",
        "consent_text": (
            "J'accepte de recevoir par e-mail des conseils pratiques, des ressources "
            "pédagogiques et des informations sur les prochaines formations de MickaelCode "
            "(facultatif, désinscription en un clic)."
        ),
    },
}

# Only URL-safe base64 token characters are permitted in download token paths
SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


def get_lead_magnet_config(slug: str):
    """
    Returns the server-authorized configuration dict for a lead magnet slug, or None.
    """
    if not slug or not isinstance(slug, str):
        return None
    return LEAD_MAGNET_REGISTRY.get(slug.strip())


def is_safe_token_format(token: str) -> bool:
    """
    Rejects empty tokens, path separators, traversal sequences, or invalid chars.
    """
    if not token or not isinstance(token, str):
        return False
    return bool(SAFE_TOKEN_RE.match(token))


def get_private_lead_magnets_dir() -> Path:
    """
    Returns the resolved private storage directory outside static/ and public media/.
    """
    raw_dir = getattr(
        settings,
        "PRIVATE_LEAD_MAGNETS_DIR",
        Path(settings.BASE_DIR) / "private_storage" / "lead_magnets",
    )
    return Path(raw_dir).resolve()


def resolve_local_archive_path(slug: str):
    """
    Safely resolves the local private ZIP file path for an authorized lead magnet.
    Checks an active LeadMagnetResource uploaded via Django Admin first,
    then falls back to PRIVATE_LEAD_MAGNETS_DIR / filename.
    Prevents directory traversal and verifies the file exists and is a valid ZIP archive.
    Returns a resolved Path if valid and available, or None otherwise.
    """
    cfg = get_lead_magnet_config(slug)
    if not cfg:
        return None

    private_dir = get_private_lead_magnets_dir()

    # 1. Check admin-uploaded LeadMagnetResource (if present and active)
    try:
        from .models import LeadMagnetResource

        resource = LeadMagnetResource.objects.filter(slug=slug, is_active=True).first()
        if resource and resource.archive_file and resource.archive_file.name:
            uploaded_candidate = Path(resource.archive_file.path).resolve()
            try:
                uploaded_candidate.relative_to(private_dir)
                if uploaded_candidate.is_file() and zipfile.is_zipfile(uploaded_candidate):
                    return uploaded_candidate
            except ValueError:
                logger.error("Blocked path traversal on LeadMagnetResource for slug=%s", slug)
    except Exception as exc:
        logger.warning("Could not inspect LeadMagnetResource for slug=%s (%s)", slug, exc.__class__.__name__)

    # 2. Fallback to standard filename in PRIVATE_LEAD_MAGNETS_DIR
    candidate = (private_dir / cfg["filename"]).resolve()

    # Defense-in-depth: ensure the resolved path stays strictly inside private_dir
    try:
        candidate.relative_to(private_dir)
    except ValueError:
        logger.error("Blocked path traversal attempt during lead magnet resolution for slug=%s", slug)
        return None

    if not candidate.is_file():
        return None

    # Verify the archive is a genuinely valid ZIP file before serving
    if not zipfile.is_zipfile(candidate):
        logger.error("Lead magnet archive failed ZIP format check for slug=%s", slug)
        return None

    return candidate


def _get_r2_client():
    """
    Builds a boto3 S3 client configured for Cloudflare R2 private bucket access.
    Never exposes credentials to callers or templates.
    """
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=getattr(settings, "R2_ENDPOINT_URL", ""),
        aws_access_key_id=getattr(settings, "R2_ACCESS_KEY_ID", ""),
        aws_secret_access_key=getattr(settings, "R2_SECRET_ACCESS_KEY", ""),
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def generate_r2_signed_download_url(slug: str):
    """
    Generates a short-lived pre-signed download URL from a private Cloudflare R2 bucket.
    Verifies object existence first via head_object so broken links are never issued.
    Returns the signed URL string, or None if unavailable/unconfigured.
    """
    cfg = get_lead_magnet_config(slug)
    if not cfg:
        return None

    bucket = (
        getattr(settings, "LEAD_MAGNET_R2_BUCKET_NAME", "")
        or getattr(settings, "R2_BUCKET_NAME", "")
    )
    access_key = getattr(settings, "R2_ACCESS_KEY_ID", "")
    secret_key = getattr(settings, "R2_SECRET_ACCESS_KEY", "")
    endpoint = getattr(settings, "R2_ENDPOINT_URL", "")
    if not (bucket and access_key and secret_key and endpoint):
        logger.warning("R2 lead magnet storage enabled but credentials/bucket are incomplete.")
        return None

    expiry = getattr(settings, "LEAD_MAGNET_SIGNED_URL_EXPIRY_SECONDS", 120)

    try:
        client = _get_r2_client()
        client.head_object(Bucket=bucket, Key=cfg["r2_key"])
        signed_url = client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": bucket,
                "Key": cfg["r2_key"],
                "ResponseContentDisposition": f'attachment; filename="{cfg["filename"]}"',
                "ResponseContentType": cfg["content_type"],
            },
            ExpiresIn=expiry,
        )
        return signed_url
    except Exception as exc:
        logger.warning("R2 private archive unavailable for slug=%s: %s", slug, exc.__class__.__name__)
        return None


def is_archive_available(slug: str) -> bool:
    """
    Checks whether the verified lead magnet archive is currently available for delivery.
    """
    if getattr(settings, "LEAD_MAGNET_USE_R2", False):
        return generate_r2_signed_download_url(slug) is not None
    return resolve_local_archive_path(slug) is not None


def send_lead_magnet_email(lead, raw_token: str, request=None) -> bool:
    """
    Sends a transactional email containing the temporary download link.
    Returns True ONLY if the email backend accepted the message; returns False on error.
    Never logs the prospect's email address in technical logs.
    """
    cfg = get_lead_magnet_config(lead.lead_magnet)
    if not cfg:
        return False

    download_path = reverse("marketing:lead_magnet_download", kwargs={"token": raw_token})
    if request is not None:
        download_url = request.build_absolute_uri(download_path)
    else:
        base_url = getattr(settings, "SITE_URL", "https://mickaelcode.com").rstrip("/")
        download_url = f"{base_url}{download_path}"

    ttl_hours = getattr(settings, "LEAD_MAGNET_TOKEN_TTL_HOURS", 24)
    max_uses = getattr(settings, "LEAD_MAGNET_TOKEN_MAX_USES", 3)

    subject = f"Ton lien de téléchargement : {cfg['title']}"
    body = (
        f"Bonjour,\n\n"
        f"Voici ton lien personnel pour télécharger {cfg['title']} ({cfg['filename']}) :\n\n"
        f"{download_url}\n\n"
        f"Ce lien temporaire est valable pendant {ttl_hours} heures (jusqu'à {max_uses} téléchargements).\n\n"
        f"Une fois l'archive décompressée, consulte le fichier README pour installer les dépendances "
        f"et lancer le projet sur ton ordinateur.\n\n"
        f"À bientôt,\n"
        f"Mickael — MickaelCode\n"
        f"https://mickaelcode.com\n"
    )

    try:
        msg = EmailMessage(
            subject=subject,
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[lead.email],
        )
        sent_count = msg.send(fail_silently=False)
        return sent_count > 0
    except Exception as exc:
        # Never log prospect PII (email) in technical logs
        logger.warning(
            "Lead magnet confirmation email failed for lead_id=%s (%s)",
            lead.pk,
            exc.__class__.__name__,
        )
        return False
