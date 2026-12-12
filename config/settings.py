"""
Django settings for MickaelCode platform.
Full-stack Python/Django architecture refactored from mickaelcode.com.
"""

from pathlib import Path
from decouple import config, Csv
import dj_database_url

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/5.1/howto/deployment/checklist/

SECRET_KEY = config(
    "SECRET_KEY",
    default="django-insecure-mickaelcode-dev-environment-secure-local-key-2026"
)

DEBUG = config("DEBUG", default=True, cast=bool)

# Production security guard for SECRET_KEY
if not DEBUG and (not SECRET_KEY or SECRET_KEY.startswith("django-insecure-")):
    raise ValueError(
        "CRITICAL SECURITY ERROR: You must configure a strong, random SECRET_KEY "
        "environment variable when DEBUG=False in production."
    )

ALLOWED_HOSTS = config(
    "ALLOWED_HOSTS",
    default="localhost,127.0.0.1,mickaelcode.com,www.mickaelcode.com,.railway.app,.up.railway.app,*.railway.app,*.up.railway.app,*.onrender.com",
    cast=Csv()
)

# Railway auto-detects external public domain
RAILWAY_PUBLIC_DOMAIN = config("RAILWAY_PUBLIC_DOMAIN", default=None)
if RAILWAY_PUBLIC_DOMAIN and RAILWAY_PUBLIC_DOMAIN not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RAILWAY_PUBLIC_DOMAIN)

# Render auto-detects external hostname
RENDER_EXTERNAL_HOSTNAME = config("RENDER_EXTERNAL_HOSTNAME", default=None)
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

CSRF_TRUSTED_ORIGINS = config(
    "CSRF_TRUSTED_ORIGINS",
    default="https://mickaelcode.com,https://www.mickaelcode.com,https://*.mickaelcode.com,https://*.railway.app,https://*.up.railway.app,https://*.onrender.com,http://127.0.0.1:8000,http://localhost:8000",
    cast=Csv()
)
if RAILWAY_PUBLIC_DOMAIN:
    railway_origin = f"https://{RAILWAY_PUBLIC_DOMAIN}"
    if railway_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(railway_origin)
if RENDER_EXTERNAL_HOSTNAME:
    render_origin = f"https://{RENDER_EXTERNAL_HOSTNAME}"
    if render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(render_origin)

# Reverse proxy SSL header (Render, Railway, Cloudflare, etc.)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")


# Custom User Model
AUTH_USER_MODEL = "accounts.User"

# Application definition
INSTALLED_APPS = [
    # Modern Admin UI (Unfold must precede django.contrib.admin)
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",

    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "storages",

    # Business applications
    "core.apps.CoreConfig",
    "accounts.apps.AccountsConfig",
    "blog.apps.BlogConfig",
    "courses.apps.CoursesConfig",
    "billing.apps.BillingConfig",
    "dashboard.apps.DashboardConfig",
    "marketing.apps.MarketingConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.global_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database configuration
# Uses SQLite for zero-friction local development, PostgreSQL via DATABASE_URL in production
DATABASES = {
    "default": dj_database_url.config(
        default=config("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# Authentication backends (allows email or username login)
AUTHENTICATION_BACKENDS = [
    "accounts.backends.EmailOrUsernameModelBackend",
    "django.contrib.auth.backends.ModelBackend",
]

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Internationalization
LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "Europe/Paris"
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Media files (User uploads, course covers, blog covers)
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(config("MEDIA_ROOT", default=str(BASE_DIR / "media")))

# Cloudflare R2 Private Lead Magnet Storage (S3-compatible via boto3)
# Non-sensitive defaults are preconfigured and remain 100% overridable via environment variables.
# Secret keys (R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY) MUST NEVER be hardcoded in code or Git.
R2_ACCOUNT_ID = config("R2_ACCOUNT_ID", default="00acfa9a8a9b6b9a660ac7150df58918")
R2_ACCESS_KEY_ID = config("R2_ACCESS_KEY_ID", default="")
R2_SECRET_ACCESS_KEY = config("R2_SECRET_ACCESS_KEY", default="")
R2_BUCKET_NAME = config("R2_BUCKET_NAME", default="mickaelcode-lead-magnets")
R2_DOWNLOAD_OBJECT_KEY = config("R2_DOWNLOAD_OBJECT_KEY", default="nextjs-studio-starter.zip")
R2_PRESIGNED_URL_TTL = config(
    "R2_PRESIGNED_URL_TTL",
    default=config("LEAD_MAGNET_SIGNED_URL_EXPIRY_SECONDS", default=300, cast=int),
    cast=int,
)
R2_ENDPOINT = config(
    "R2_ENDPOINT",
    default=config(
        "R2_ENDPOINT_URL",
        default=f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com" if R2_ACCOUNT_ID else "",
    ),
)
# Backward-compatible aliases
R2_ENDPOINT_URL = R2_ENDPOINT
LEAD_MAGNET_SIGNED_URL_EXPIRY_SECONDS = R2_PRESIGNED_URL_TTL

# Private Lead Magnet Storage Configuration (NEVER served via static/ or public media/)
PRIVATE_LEAD_MAGNETS_DIR = Path(
    config("PRIVATE_LEAD_MAGNETS_DIR", default=str(BASE_DIR / "private_storage" / "lead_magnets"))
)
_raw_lead_magnet_use_r2 = config("LEAD_MAGNET_USE_R2", default="").strip().lower()
if _raw_lead_magnet_use_r2 in ("true", "1", "yes", "on"):
    LEAD_MAGNET_USE_R2 = True
elif _raw_lead_magnet_use_r2 in ("false", "0", "no", "off"):
    LEAD_MAGNET_USE_R2 = False
else:
    # Auto-enable R2 private storage when all required R2 credentials and bucket are configured
    LEAD_MAGNET_USE_R2 = bool(
        R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY and R2_BUCKET_NAME and R2_ENDPOINT
    )

LEAD_MAGNET_R2_BUCKET_NAME = config("LEAD_MAGNET_R2_BUCKET_NAME", default=R2_BUCKET_NAME)
LEAD_MAGNET_TOKEN_TTL_HOURS = config("LEAD_MAGNET_TOKEN_TTL_HOURS", default=24, cast=int)
LEAD_MAGNET_TOKEN_MAX_USES = config("LEAD_MAGNET_TOKEN_MAX_USES", default=3, cast=int)

# Persistent Public Media Storage on a SEPARATE Cloudflare R2 bucket
# (NEVER reuses or exposes the private lead-magnet bucket `mickaelcode-lead-magnets`)
USE_R2 = config("USE_R2", default=False, cast=bool)
R2_MEDIA_BUCKET_NAME = config("R2_MEDIA_BUCKET_NAME", default="").strip()
R2_MEDIA_ACCESS_KEY_ID = config("R2_MEDIA_ACCESS_KEY_ID", default=R2_ACCESS_KEY_ID).strip()
R2_MEDIA_SECRET_ACCESS_KEY = config("R2_MEDIA_SECRET_ACCESS_KEY", default=R2_SECRET_ACCESS_KEY).strip()
R2_MEDIA_PUBLIC_URL = config("R2_MEDIA_PUBLIC_URL", default="").strip()
R2_CUSTOM_DOMAIN = config("R2_CUSTOM_DOMAIN", default="").strip()

from core.storage import normalize_public_domain as _normalize_public_domain

_r2_media_domain = _normalize_public_domain(R2_MEDIA_PUBLIC_URL or R2_CUSTOM_DOMAIN)

# Activate persistent Cloudflare R2 media storage when a dedicated public media bucket
# and valid R2 credentials are configured (auto-detected even if USE_R2 is omitted,
# unless explicitly forced off when R2_MEDIA_BUCKET_NAME is empty).
MEDIA_USE_R2 = bool(
    R2_MEDIA_BUCKET_NAME
    and R2_MEDIA_BUCKET_NAME != LEAD_MAGNET_R2_BUCKET_NAME
    and R2_MEDIA_ACCESS_KEY_ID
    and R2_MEDIA_SECRET_ACCESS_KEY
    and R2_ENDPOINT
    and "<ACCOUNT_ID>" not in R2_ENDPOINT
)

if MEDIA_USE_R2:
    STORAGES = {
        "default": {
            "BACKEND": "core.storage.CloudflareR2MediaStorage",
            "OPTIONS": {
                "access_key": R2_MEDIA_ACCESS_KEY_ID,
                "secret_key": R2_MEDIA_SECRET_ACCESS_KEY,
                "bucket_name": R2_MEDIA_BUCKET_NAME,
                "endpoint_url": R2_ENDPOINT,
                "custom_domain": _r2_media_domain or None,
                "file_overwrite": False,
                "default_acl": None,  # Cloudflare R2 does not support S3 ACLs
                "signature_version": "s3v4",
                "querystring_auth": not bool(_r2_media_domain),
                "querystring_expire": 3600,
            },
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage" if not DEBUG else "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    if _r2_media_domain:
        MEDIA_URL = f"https://{_r2_media_domain}/"
else:
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage" if not DEBUG else "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Auth Redirects
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "dashboard:overview"
LOGOUT_REDIRECT_URL = "core:home"

# Stripe configuration
STRIPE_PUBLIC_KEY = config("STRIPE_PUBLIC_KEY", default="")
STRIPE_SECRET_KEY = config("STRIPE_SECRET_KEY", default="")
STRIPE_WEBHOOK_SECRET = config("STRIPE_WEBHOOK_SECRET", default="")

# Marketing & Newsletter (Brevo / MailerLite)
NEWSLETTER_PROVIDER = config("NEWSLETTER_PROVIDER", default="brevo")
BREVO_API_KEY = config("BREVO_API_KEY", default="")
BREVO_LIST_ID = config("BREVO_LIST_ID", default=1, cast=int)

# Video Streaming / Bunny Stream / Mux
VIDEO_PROVIDER = config("VIDEO_PROVIDER", default="bunny")
BUNNY_STREAM_LIBRARY_ID = config("BUNNY_STREAM_LIBRARY_ID", default="")
BUNNY_STREAM_API_KEY = config("BUNNY_STREAM_API_KEY", default="")
BUNNY_STREAM_TOKEN_KEY = config("BUNNY_STREAM_TOKEN_KEY", default="")

# Email Settings
EMAIL_BACKEND = config("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = config("EMAIL_HOST", default="")
EMAIL_PORT = config("EMAIL_PORT", default=587, cast=int)
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
EMAIL_USE_SSL = config("EMAIL_USE_SSL", default=False, cast=bool)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="MickaelCode <contact@mickaelcode.com>")
CONTACT_EMAIL = config("CONTACT_EMAIL", default="mickaelbn@gmail.com")
EMAIL_TIMEOUT = config("EMAIL_TIMEOUT", default=5, cast=int)
SITE_URL = config("SITE_URL", default="http://127.0.0.1:8000")

# Security in Production
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=True, cast=bool)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Django Unfold Theme Customization
UNFOLD = {
    "SITE_TITLE": "MickaelCode Admin",
    "SITE_HEADER": "MickaelCode Dashboard",
    "SITE_URL": "/",
    "DASHBOARD_CALLBACK": "core.admin.dashboard_callback",
    "COLORS": {
        "primary": {
            "50": "240 253 250",
            "100": "204 251 241",
            "200": "153 246 228",
            "300": "94 234 212",
            "400": "45 212 191",
            "500": "0 255 255", # Cyan signature
            "600": "13 148 136",
            "700": "15 118 110",
            "800": "17 94 89",
            "900": "19 78 74",
            "950": "4 47 46",
        },
    },
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": True,
        "navigation": [
            {
                "title": "Gestion du Contenu",
                "separator": True,
                "items": [
                    {
                        "title": "Articles de Blog",
                        "icon": "article",
                        "link": "/admin/blog/post/",
                    },
                    {
                        "title": "Catégories Blog",
                        "icon": "category",
                        "link": "/admin/blog/category/",
                    },
                    {
                        "title": "Réalisations Portfolio",
                        "icon": "work",
                        "link": "/admin/core/portfolioproject/",
                    },
                    {
                        "title": "Compétences",
                        "icon": "psychology",
                        "link": "/admin/core/skill/",
                    },
                ],
            },
            {
                "title": "E-Learning & Formations",
                "separator": True,
                "items": [
                    {
                        "title": "Formations Vidéo",
                        "icon": "school",
                        "link": "/admin/courses/course/",
                    },
                    {
                        "title": "Modules",
                        "icon": "view_module",
                        "link": "/admin/courses/module/",
                    },
                    {
                        "title": "Leçons",
                        "icon": "play_lesson",
                        "link": "/admin/courses/lesson/",
                    },
                    {
                        "title": "Inscriptions & Accès",
                        "icon": "badge",
                        "link": "/admin/courses/enrollment/",
                    },
                ],
            },
            {
                "title": "Ventes & Facturation",
                "separator": True,
                "items": [
                    {
                        "title": "Commandes Stripe",
                        "icon": "shopping_cart",
                        "link": "/admin/billing/order/",
                    },
                    {
                        "title": "Événements Webhook",
                        "icon": "webhook",
                        "link": "/admin/billing/paymentwebhookevent/",
                    },
                ],
            },
            {
                "title": "Marketing & Utilisateurs",
                "separator": True,
                "items": [
                    {
                        "title": "Utilisateurs",
                        "icon": "person",
                        "link": "/admin/accounts/user/",
                    },
                    {
                        "title": "Abonnés Newsletter",
                        "icon": "mail",
                        "link": "/admin/marketing/newslettersubscriber/",
                    },
                    {
                        "title": "Fichiers Lead Magnet (ZIP)",
                        "icon": "folder_zip",
                        "link": "/admin/marketing/leadmagnetresource/",
                    },
                    {
                        "title": "Prospects Lead Magnet",
                        "icon": "download",
                        "link": "/admin/marketing/leadmagnetlead/",
                    },
                    {
                        "title": "Conversions Lead Magnet",
                        "icon": "bar_chart",
                        "link": "/admin/marketing/leadmagnetevent/",
                    },
                    {
                        "title": "Messages de Contact",
                        "icon": "chat",
                        "link": "/admin/core/contactmessage/",
                    },
                ],
            },
        ],
    },
}
