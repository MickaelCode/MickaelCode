"""
URL configuration for MickaelCode platform.
"""

from django.conf import settings
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path, re_path
from django.views.static import serve
from core.sitemaps import StaticViewSitemap, BlogPostSitemap, CourseSitemap, ProjectSitemap
from marketing.views import starter_kit_nextjs_view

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

# Serve uploaded media files when using local or Railway Volume storage (not Cloudflare R2).
# Private lead magnet archives live outside MEDIA_ROOT and remain inaccessible here.
if not getattr(settings, "USE_R2", False):
    urlpatterns += [
        re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
    ]

# Custom Error Views
handler404 = "core.views.custom_404_view"
handler500 = "core.views.custom_500_view"
