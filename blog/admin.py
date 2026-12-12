from django.conf import settings
from django.contrib import admin, messages
from unfold.admin import ModelAdmin
from .models import Category, Tag, Post


@admin.register(Category)
class CategoryAdmin(ModelAdmin):
    list_display = ["name", "slug"]
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ["name"]


@admin.register(Tag)
class TagAdmin(ModelAdmin):
    list_display = ["name", "slug"]
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ["name"]


@admin.register(Post)
class PostAdmin(ModelAdmin):
    list_display = [
        "title",
        "author",
        "category",
        "status",
        "cover_image_status",
        "published_at",
        "reading_time_minutes",
        "views_count",
    ]
    list_filter = ["status", "category", "tags", "published_at"]
    search_fields = ["title", "excerpt", "content_markdown"]
    prepopulated_fields = {"slug": ("title",)}
    autocomplete_fields = ["category", "tags", "author"]
    readonly_fields = [
        "cover_image_status",
        "social_image_status",
        "reading_time_minutes",
        "views_count",
        "created_at",
        "updated_at",
    ]
    fieldsets = (
        (
            "Contenu de l'article",
            {
                "fields": (
                    "title",
                    "slug",
                    "author",
                    "category",
                    "tags",
                    "cover_image",
                    "cover_image_status",
                    "excerpt",
                    "content_markdown",
                )
            },
        ),
        (
            "Publication & Visibilité",
            {
                "fields": (
                    "status",
                    "published_at",
                    "reading_time_minutes",
                    "views_count",
                )
            },
        ),
        (
            "Optimisation SEO & Réseaux Sociaux",
            {
                "fields": (
                    "meta_title",
                    "meta_description",
                    "social_image",
                    "social_image_status",
                )
            },
        ),
        (
            "Traçabilité",
            {"fields": ("created_at", "updated_at")},
        ),
    )

    @admin.display(description="État image couverture")
    def cover_image_status(self, obj):
        if not obj or not obj.cover_image:
            return "Aucune image"
        if obj.cover_image_exists():
            backend = "Cloudflare R2" if getattr(settings, "MEDIA_USE_R2", False) else "Local"
            return f"OK ({backend})"
        return f"FICHIER MANQUANT ({obj.cover_image.name})"

    @admin.display(description="État image sociale")
    def social_image_status(self, obj):
        if not obj or not obj.social_image:
            return "Aucune image"
        if obj.social_image_exists():
            backend = "Cloudflare R2" if getattr(settings, "MEDIA_USE_R2", False) else "Local"
            return f"OK ({backend})"
        return f"FICHIER MANQUANT ({obj.social_image.name})"

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.cover_image and not obj.cover_image_exists():
            messages.warning(
                request,
                f"Attention : le fichier d'image de couverture '{obj.cover_image.name}' est introuvable dans le stockage actif.",
            )
        if obj.social_image and not obj.social_image_exists():
            messages.warning(
                request,
                f"Attention : le fichier d'image sociale '{obj.social_image.name}' est introuvable dans le stockage actif.",
            )
