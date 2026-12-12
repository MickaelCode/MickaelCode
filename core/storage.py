"""
Persistent media storage backend and diagnostics for MickaelCode.
Supports Cloudflare R2 (S3-compatible via django-storages + boto3 >= 1.36)
while cleanly falling back to local/Volume FileSystemStorage in development.
"""

from urllib.parse import urlparse
from django.conf import settings
from storages.backends.s3 import S3Storage


def normalize_public_domain(raw_value: str) -> str:
    """
    Normalizes either a full URL ('https://pub-xxxx.r2.dev/') or a bare domain
    ('media.mickaelcode.com') into a clean hostname for django-storages custom_domain.
    """
    value = (raw_value or "").strip()
    if not value:
        return ""
    if "://" in value:
        parsed = urlparse(value)
        host = parsed.netloc.strip("/")
        path = parsed.path.strip("/")
        return f"{host}/{path}" if path else host
    return value.strip("/")


def build_r2_botocore_config():
    """
    Builds a botocore Config compatible with Cloudflare R2 and boto3 >= 1.36
    (disables unsupported automatic CRC32 request checksum headers on R2).
    """
    from botocore.config import Config

    base_kwargs = {
        "signature_version": "s3v4",
        "s3": {"addressing_style": "path"},
    }
    try:
        return Config(
            **base_kwargs,
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
    except TypeError:
        return Config(**base_kwargs)


class CloudflareR2MediaStorage(S3Storage):
    """
    Persistent S3-compatible media storage tailored for Cloudflare R2.
    - Uses path-style addressing, SigV4, region 'auto', and R2-safe checksum flags.
    - Never sends unsupported S3 ACL headers.
    - Never overwrites existing files with the same name (file_overwrite=False).
    - Emits permanent public CDN URLs when custom_domain is set, or signed URLs otherwise
      so media URLs NEVER point to an unauthorized unsigned r2.cloudflarestorage.com URL.
    """

    def __init__(self, **options):
        options.setdefault("region_name", "auto")
        options.setdefault("addressing_style", "path")
        options.setdefault("signature_version", "s3v4")
        options.setdefault("default_acl", None)
        options.setdefault("file_overwrite", False)
        options.setdefault("client_config", build_r2_botocore_config())
        if options.get("custom_domain"):
            options.setdefault("querystring_auth", False)
        else:
            options.setdefault("querystring_auth", True)
            options.setdefault("querystring_expire", 3600)
        options.setdefault(
            "object_parameters",
            {"CacheControl": "public, max-age=31536000"},
        )
        super().__init__(**options)


def get_media_storage_status() -> dict:
    """
    Returns a safe diagnostic summary of active media storage (never includes secrets).
    """
    use_r2 = bool(getattr(settings, "MEDIA_USE_R2", False))
    if use_r2:
        return {
            "backend": "Cloudflare R2",
            "persistent": True,
            "bucket": getattr(settings, "R2_MEDIA_BUCKET_NAME", ""),
            "media_url": getattr(settings, "MEDIA_URL", "/media/"),
        }
    return {
        "backend": "FileSystemStorage (local)",
        "persistent": False,
        "media_root": str(getattr(settings, "MEDIA_ROOT", "")),
        "media_url": getattr(settings, "MEDIA_URL", "/media/"),
    }
