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
        "r2_key": "nextjs-studio-starter.zip",
        "r2_fallback_keys": ["private/lead-magnets/nextjs-studio-starter.zip"],
        "content_type": "application/zip",
        "consent_text": (
            "Je souhaite recevoir par e-mail des conseils, ressources et actualités "
            "sur le développement web et l'IA. Je pourrai me désinscrire à tout moment."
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


def get_r2_configuration_status():
    """
    Inspects Cloudflare R2 settings and returns a safe diagnostic dict
    listing ONLY missing variable names (never secret values).
    """
    account_id = (getattr(settings, "R2_ACCOUNT_ID", "") or "").strip()
    access_key = (getattr(settings, "R2_ACCESS_KEY_ID", "") or "").strip()
    secret_key = (getattr(settings, "R2_SECRET_ACCESS_KEY", "") or "").strip()
    bucket = (
        getattr(settings, "LEAD_MAGNET_R2_BUCKET_NAME", "")
        or getattr(settings, "R2_BUCKET_NAME", "")
        or ""
    ).strip()
    endpoint = (
        getattr(settings, "R2_ENDPOINT", "")
        or getattr(settings, "R2_ENDPOINT_URL", "")
        or ""
    ).strip()
    if not endpoint and account_id:
        endpoint = f"https://{account_id}.r2.cloudflarestorage.com"

    missing = []
    if not account_id and not endpoint:
        missing.append("R2_ACCOUNT_ID")
    if not access_key:
        missing.append("R2_ACCESS_KEY_ID")
    if not secret_key:
        missing.append("R2_SECRET_ACCESS_KEY")
    if not bucket:
        missing.append("R2_BUCKET_NAME")

    endpoint_valid = (
        bool(endpoint)
        and endpoint.startswith("https://")
        and "<ACCOUNT_ID>" not in endpoint
        and "<account_id>" not in endpoint
    )
    if not endpoint_valid and "R2_ACCOUNT_ID" not in missing:
        missing.append("R2_ENDPOINT")

    return {
        "is_complete": len(missing) == 0,
        "missing": missing,
        "has_partial_secrets": bool(access_key) != bool(secret_key),
        "bucket": bucket,
    }


def get_r2_config():
    """
    Returns validated Cloudflare R2 configuration dict for the private lead-magnet bucket,
    or None if credentials/bucket/endpoint are incomplete or still contain placeholders.
    Never exposes secrets to callers outside server-side storage helpers.
    """
    account_id = (getattr(settings, "R2_ACCOUNT_ID", "") or "").strip()
    access_key = (getattr(settings, "R2_ACCESS_KEY_ID", "") or "").strip()
    secret_key = (getattr(settings, "R2_SECRET_ACCESS_KEY", "") or "").strip()
    bucket = (
        getattr(settings, "LEAD_MAGNET_R2_BUCKET_NAME", "")
        or getattr(settings, "R2_BUCKET_NAME", "")
        or ""
    ).strip()
    endpoint = (
        getattr(settings, "R2_ENDPOINT", "")
        or getattr(settings, "R2_ENDPOINT_URL", "")
        or ""
    ).strip()

    if not endpoint and account_id:
        endpoint = f"https://{account_id}.r2.cloudflarestorage.com"

    if not (access_key and secret_key and bucket and endpoint):
        if bool(access_key) != bool(secret_key):
            status = get_r2_configuration_status()
            logger.warning(
                "Configuration Cloudflare R2 incomplète : variable(s) manquante(s) %s",
                ", ".join(status["missing"]),
            )
        return None
    if "<ACCOUNT_ID>" in endpoint or "<account_id>" in endpoint:
        return None
    if not endpoint.startswith("https://"):
        logger.error("Rejected non-HTTPS R2 endpoint configuration.")
        return None

    return {
        "account_id": account_id,
        "access_key": access_key,
        "secret_key": secret_key,
        "bucket": bucket,
        "endpoint": endpoint.rstrip("/"),
    }


def is_r2_lead_magnet_enabled() -> bool:
    """
    Returns True if lead magnets should be served from the private Cloudflare R2 bucket.
    Respects explicit settings.LEAD_MAGNET_USE_R2 (True/False); if None, auto-detects from R2 credentials.
    Also detects partial R2 secret configuration safely so downloads fail closed rather than silently falling back.
    """
    flag = getattr(settings, "LEAD_MAGNET_USE_R2", None)
    if flag is False:
        # Even if LEAD_MAGNET_USE_R2 defaulted to False at import time, detect runtime/partial secret config
        status = get_r2_configuration_status()
        if status["has_partial_secrets"]:
            logger.warning(
                "Configuration Cloudflare R2 partielle détectée : variable(s) manquante(s) %s",
                ", ".join(status["missing"]),
            )
            return True
        return False
    if flag is True:
        return True
    status = get_r2_configuration_status()
    if status["has_partial_secrets"]:
        logger.warning(
            "Configuration Cloudflare R2 partielle détectée : variable(s) manquante(s) %s",
            ", ".join(status["missing"]),
        )
        return True
    return status["is_complete"]


def _get_r2_client(r2_cfg=None):
    """
    Builds a boto3 S3 client configured for Cloudflare R2 private bucket access.
    Includes boto3 >= 1.36 checksum compatibility flags for Cloudflare R2.
    Never exposes credentials to callers or templates.
    """
    import boto3
    from botocore.config import Config

    cfg = r2_cfg or get_r2_config()
    if not cfg:
        raise RuntimeError("Cloudflare R2 configuration is incomplete.")

    config_kwargs = {
        "signature_version": "s3v4",
        "s3": {"addressing_style": "path"},
    }
    try:
        botocore_cfg = Config(
            **config_kwargs,
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
    except TypeError:
        botocore_cfg = Config(**config_kwargs)

    return boto3.client(
        "s3",
        endpoint_url=cfg["endpoint"],
        aws_access_key_id=cfg["access_key"],
        aws_secret_access_key=cfg["secret_key"],
        region_name="auto",
        config=botocore_cfg,
    )


def get_r2_presigned_ttl() -> int:
    """
    Returns bounded pre-signed URL TTL in seconds (default 300s, clamped between 30s and 3600s).
    Reads R2_PRESIGNED_URL_TTL first, with backward-compatible fallback to LEAD_MAGNET_SIGNED_URL_EXPIRY_SECONDS.
    """
    raw = getattr(settings, "R2_PRESIGNED_URL_TTL", None)
    if raw is None:
        raw = getattr(settings, "LEAD_MAGNET_SIGNED_URL_EXPIRY_SECONDS", 300)
    try:
        ttl = int(raw)
    except (TypeError, ValueError):
        ttl = 300
    return max(30, min(ttl, 3600))


def get_r2_object_keys_for_slug(slug: str):
    """
    Returns ordered list of server-authorized R2 object keys for a lead magnet slug.
    Uses R2_DOWNLOAD_OBJECT_KEY when configured (and valid), followed by registry defaults.
    """
    cfg = get_lead_magnet_config(slug)
    if not cfg:
        return []

    keys = []
    configured_key = (getattr(settings, "R2_DOWNLOAD_OBJECT_KEY", "") or "").strip().lstrip("/")
    if configured_key and ".." not in configured_key and "\\" not in configured_key:
        keys.append(configured_key)

    for fallback_key in [cfg["r2_key"]] + list(cfg.get("r2_fallback_keys", [])):
        if fallback_key and fallback_key not in keys:
            keys.append(fallback_key)

    return keys


def get_r2_object_metadata(slug: str):
    """
    Checks whether the authorized lead magnet ZIP exists in the private Cloudflare R2 bucket.
    Checks R2_DOWNLOAD_OBJECT_KEY first, then registry defaults.
    Returns (object_key, content_length) if found, or (None, None) on missing/error.
    """
    cfg = get_lead_magnet_config(slug)
    if not cfg:
        return None, None

    r2_cfg = get_r2_config()
    if not r2_cfg:
        logger.warning("R2 lead magnet storage enabled but credentials/bucket/endpoint are incomplete.")
        return None, None

    candidate_keys = get_r2_object_keys_for_slug(slug)

    try:
        client = _get_r2_client(r2_cfg)
    except Exception as exc:
        logger.error("Failed to initialize R2 S3 client (%s)", exc.__class__.__name__)
        return None, None

    from botocore.exceptions import ClientError

    for key in candidate_keys:
        try:
            head = client.head_object(Bucket=r2_cfg["bucket"], Key=key)
            return key, int(head.get("ContentLength", 0))
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if error_code in ("404", "NoSuchKey", "NotFound") or http_status == 404:
                continue
            if error_code in ("403", "AccessDenied", "Forbidden") or http_status == 403:
                logger.error(
                    "R2 permission denied (403) accessing private bucket for slug=%s",
                    slug,
                )
                return None, None
            logger.warning(
                "R2 head_object error for slug=%s (code=%s, status=%s)",
                slug,
                error_code,
                http_status,
            )
            return None, None
        except Exception as exc:
            logger.warning("R2 head_object exception for slug=%s (%s)", slug, exc.__class__.__name__)
            return None, None

    return None, None


def upload_file_to_r2(slug: str, source) -> bool:
    """
    Uploads a validated ZIP archive (Path or file-like object) to the private R2 bucket.
    Never sets any public ACL; enforces application/zip and attachment Content-Disposition.
    """
    cfg = get_lead_magnet_config(slug)
    r2_cfg = get_r2_config()
    if not cfg or not r2_cfg:
        return False

    target_keys = get_r2_object_keys_for_slug(slug)
    target_key = target_keys[0] if target_keys else cfg["r2_key"]

    try:
        client = _get_r2_client(r2_cfg)
        if isinstance(source, (str, Path)):
            path = Path(source)
            if not path.is_file() or not zipfile.is_zipfile(path):
                logger.error("Refused to upload non-ZIP file to R2 for slug=%s", slug)
                return False
            with open(path, "rb") as fh:
                client.put_object(
                    Bucket=r2_cfg["bucket"],
                    Key=target_key,
                    Body=fh,
                    ContentType=cfg["content_type"],
                    ContentDisposition=f'attachment; filename="{cfg["filename"]}"',
                )
        else:
            try:
                source.seek(0)
            except Exception:
                pass
            if not zipfile.is_zipfile(source):
                logger.error("Refused to upload invalid ZIP stream to R2 for slug=%s", slug)
                return False
            try:
                source.seek(0)
            except Exception:
                pass
            client.put_object(
                Bucket=r2_cfg["bucket"],
                Key=target_key,
                Body=source,
                ContentType=cfg["content_type"],
                ContentDisposition=f'attachment; filename="{cfg["filename"]}"',
            )
        return True
    except Exception as exc:
        logger.error("Failed to upload private lead magnet to R2 for slug=%s (%s)", slug, exc.__class__.__name__)
        return False


def generate_r2_signed_download_url(slug: str):
    """
    Generates a short-lived pre-signed download URL from the private Cloudflare R2 bucket.
    Verifies object existence first via head_object so broken links are never issued.
    Returns the signed URL string, or None if unavailable/unconfigured.
    """
    cfg = get_lead_magnet_config(slug)
    if not cfg:
        return None

    r2_cfg = get_r2_config()
    if not r2_cfg:
        logger.warning("R2 lead magnet storage enabled but credentials/bucket/endpoint are incomplete.")
        return None

    object_key, _ = get_r2_object_metadata(slug)
    if not object_key:
        return None

    expiry = get_r2_presigned_ttl()

    try:
        client = _get_r2_client(r2_cfg)
        signed_url = client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": r2_cfg["bucket"],
                "Key": object_key,
                "ResponseContentDisposition": f'attachment; filename="{cfg["filename"]}"',
                "ResponseContentType": cfg["content_type"],
            },
            ExpiresIn=expiry,
        )
        return signed_url
    except Exception as exc:
        logger.warning("R2 signed URL generation failed for slug=%s (%s)", slug, exc.__class__.__name__)
        return None


def is_archive_available(slug: str) -> bool:
    """
    Checks whether the verified lead magnet archive is currently available for delivery.
    """
    if is_r2_lead_magnet_enabled():
        object_key, _ = get_r2_object_metadata(slug)
        return object_key is not None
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
