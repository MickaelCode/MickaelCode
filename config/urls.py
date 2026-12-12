"""
URL configuration for MickaelCode platform.
"""

from django.conf import settings
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.http import Http404
from django.urls import include, path, re_path
from django.views.static import serve
from core.sitemaps import StaticViewSitemap, BlogPostSitemap, CourseSitemap, ProjectSitemap
from marketing.views import starter_kit_nextjs_view


def serve_public_media(request, path):
    """
    Serves public uploaded media files (blog covers, avatars, etc.) from MEDIA_ROOT
    when local/Railway Volume storage is used, while strictly blocking hidden/private
    folders and ZIP archives from ever being served publicly.
    """
    normalized = (path or "").replace("\\", "/").lstrip("/")
    segments = [seg for seg in normalized.split("/") if seg]
    if (
        not segments
        or any(seg.startswith(".") or seg.startswith("_private") or seg == "private_storage" for seg in segments)
        or normalized.lower().endswith(".zip")
    ):
        raise Http404("Fichier introuvable.")
    return serve(request, path, document_root=settings.MEDIA_ROOT)

sitemaps = {
    "static": StaticViewSitemap,
    "courses": CourseSitemap,
    "blog": BlogPostSitemap,
    "projects": ProjectSitemap,
}

urlpatterns = [
    # Administration
    path("admin/", admin.site.urls),

    # XML Sitemap
    path("sitemap.xml", sitemap, {"sitemaps": sitemaps}, name="django.contrib.sitemaps.views.sitemap"),

    # Dedicated Lead Magnet Landing Page
    path("starter-kit-nextjs/", starter_kit_nextjs_view, name="starter_kit_nextjs"),

    # Applications
    path("", include("core.urls")),
    path("accounts/", include("accounts.urls")),
    path("blog/", include("blog.urls")),
    path("courses/", include("courses.urls")),
    path("billing/", include("billing.urls")),
    path("dashboard/", include("dashboard.urls")),
    path("marketing/", include("marketing.urls")),
]

# Serve public uploaded media files when using local or Railway Volume storage (not Cloudflare R2 Media).
# Private lead magnet archives and .zip files are strictly blocked here.
if not getattr(settings, "MEDIA_USE_R2", False):
    urlpatterns += [
        re_path(r"^media/(?P<path>.*)$", serve_public_media),
    ]

# Custom Error Views
handler404 = "core.views.custom_404_view"
handler500 = "core.views.custom_500_view"
