import csv
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.utils import timezone
from unfold.admin import ModelAdmin
from .models import (
    LeadMagnetDownloadToken,
    LeadMagnetEvent,
    LeadMagnetLead,
    LeadMagnetResource,
    NewsletterSubscriber,
)


def _csv_safe(value):
    """
    Neutralizes spreadsheet formula injection (=, +, -, @, tab, CR) on CSV export.
    """
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


@admin.register(NewsletterSubscriber)
class NewsletterSubscriberAdmin(ModelAdmin):
    list_display = [
        "email",
        "first_name",
        "status",
        "source",
        "consent_given",
        "consent_timestamp",
        "is_synced",
    ]
    list_filter = ["status", "consent_given", "is_synced", "source"]
    search_fields = ["email", "first_name", "brevo_contact_id"]
    readonly_fields = [
        "consent_timestamp",
        "consent_ip",
        "unsubscribe_token",
        "created_at",
        "updated_at",
        "last_synced_at",
    ]
    actions = ["sync_with_provider", "mark_unsubscribed"]

    def sync_with_provider(self, request, queryset):
        from .services import get_newsletter_service
        service = get_newsletter_service()
        count = 0
        for sub in queryset.filter(status="subscribed"):
            if service.sync_contact(sub):
                count += 1
        self.message_user(request, f"{count} contacts synchronisés avec succès.")
    sync_with_provider.short_description = "Synchroniser avec le fournisseur e-mail"

    def mark_unsubscribed(self, request, queryset):
        queryset.update(status="unsubscribed")
        self.message_user(request, "Les abonnés sélectionnés ont été désinscrits.")
    mark_unsubscribed.short_description = "Désinscrire les abonnés sélectionnés"


@admin.register(LeadMagnetLead)
class LeadMagnetLeadAdmin(ModelAdmin):
    list_display = [
        "email",
        "lead_magnet",
        "source",
        "request_count",
        "download_count",
        "marketing_consent",
        "marketing_consent_at",
        "unsubscribed_at",
        "last_requested_at",
        "created_at",
    ]
    list_filter = [
        "lead_magnet",
        "marketing_consent",
        "source",
        "created_at",
        "last_requested_at",
        "downloaded_at",
    ]
    search_fields = ["email", "source", "lead_magnet"]
    date_hierarchy = "created_at"
    readonly_fields = [
        "request_count",
        "last_requested_at",
        "marketing_consent_at",
        "marketing_consent_ip",
        "marketing_consent_text",
        "unsubscribed_at",
        "downloaded_at",
        "download_count",
        "created_at",
        "updated_at",
    ]
    actions = ["export_as_csv", "revoke_marketing_consent"]

    @admin.action(description="Exporter les prospects sélectionnés en CSV")
    def export_as_csv(self, request, queryset):
        if not (request.user.is_superuser or request.user.has_perm("marketing.view_leadmagnetlead")):
            raise PermissionDenied("Permission insuffisante pour exporter les prospects.")

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="prospects-lead-magnets.csv"'
        response["X-Content-Type-Options"] = "nosniff"
        # UTF-8 BOM for seamless Excel compatibility
        response.write("\ufeff")

        writer = csv.writer(response)
        writer.writerow([
            "Email",
            "Lead Magnet",
            "Source",
            "Nombre Demandes",
            "Dernière Demande",
            "Consentement Marketing",
            "Date Consentement",
            "Date Désinscription",
            "Nombre Téléchargements",
            "Dernier Téléchargement",
            "Date Création",
        ])

        for lead in queryset.iterator():
            writer.writerow([
                _csv_safe(lead.email),
                _csv_safe(lead.lead_magnet),
                _csv_safe(lead.source),
                lead.request_count,
                lead.last_requested_at.isoformat() if lead.last_requested_at else "",
                "Oui" if lead.marketing_consent else "Non",
                lead.marketing_consent_at.isoformat() if lead.marketing_consent_at else "",
                lead.unsubscribed_at.isoformat() if lead.unsubscribed_at else "",
                lead.download_count,
                lead.downloaded_at.isoformat() if lead.downloaded_at else "",
                lead.created_at.isoformat() if lead.created_at else "",
            ])
        return response

    @admin.action(description="Révoquer le consentement marketing (RGPD)")
    def revoke_marketing_consent(self, request, queryset):
        now = timezone.now()
        updated = queryset.filter(marketing_consent=True).update(
            marketing_consent=False,
            unsubscribed_at=now,
        )
        self.message_user(request, f"Consentement marketing révoqué pour {updated} prospect(s).")


@admin.register(LeadMagnetResource)
class LeadMagnetResourceAdmin(ModelAdmin):
    list_display = [
        "slug",
        "title",
        "download_filename",
        "archive_status",
        "is_active",
        "updated_at",
    ]
    list_filter = ["is_active", "updated_at"]
    search_fields = ["slug", "title", "download_filename"]
    readonly_fields = ["archive_status", "created_at", "updated_at"]
    fieldsets = (
        (
            "Ressource téléchargeable (Stockage privé)",
            {
                "fields": (
                    "slug",
                    "title",
                    "download_filename",
                    "archive_file",
                    "is_active",
                    "archive_status",
                )
            },
        ),
        (
            "Dates",
            {"fields": ("created_at", "updated_at")},
        ),
    )

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # If R2 private storage is active and a ZIP file was uploaded, sync it directly to the private R2 bucket
        if "archive_file" in form.changed_data and obj.archive_file and obj.archive_file.name:
            from django.contrib import messages
            from .lead_magnets import is_r2_lead_magnet_enabled, upload_file_to_r2

            if is_r2_lead_magnet_enabled():
                ok = upload_file_to_r2(obj.slug, obj.archive_file.path)
                if ok:
                    self.message_user(
                        request,
                        "Archive ZIP synchronisée avec succès sur le bucket privé Cloudflare R2.",
                        level=messages.SUCCESS,
                    )
                else:
                    self.message_user(
                        request,
                        "Archive enregistrée localement, mais la synchronisation vers Cloudflare R2 a échoué. Vérifiez les identifiants R2.",
                        level=messages.WARNING,
                    )

    @admin.display(description="État de l'archive privée")
    def archive_status(self, obj):
        from .lead_magnets import (
            get_r2_config,
            get_r2_configuration_status,
            get_r2_object_metadata,
            is_r2_lead_magnet_enabled,
            resolve_local_archive_path,
        )

        if not obj or not obj.slug:
            return "Non enregistrée"
        if is_r2_lead_magnet_enabled():
            r2_status = get_r2_configuration_status()
            if not r2_status["is_complete"]:
                missing = ", ".join(r2_status["missing"])
                return f"Configuration R2 incomplète (manquant : {missing})"
            r2_cfg = get_r2_config()
            bucket_label = r2_cfg["bucket"] if r2_cfg else "R2 non configuré"
            key, size_bytes = get_r2_object_metadata(obj.slug)
            if key:
                size_mb = (size_bytes or 0) / (1024 * 1024)
                return f"Cloudflare R2 ({bucket_label}) — Prête ({size_mb:.2f} Mo)"
            return f"Absente du bucket R2 ({bucket_label}) — uploadez le ZIP ci-dessus"

        path = resolve_local_archive_path(obj.slug)
        if path and path.is_file():
            size_mb = path.stat().st_size / (1024 * 1024)
            return f"Stockage privé local — Prête ({size_mb:.2f} Mo)"
        return "Aucune archive ZIP détectée — uploadez le fichier ci-dessus"


@admin.register(LeadMagnetDownloadToken)
class LeadMagnetDownloadTokenAdmin(ModelAdmin):
    list_display = [
        "id",
        "lead",
        "use_count",
        "max_uses",
        "expires_at",
        "last_used_at",
        "created_at",
    ]
    list_filter = ["created_at", "expires_at"]
    search_fields = ["lead__email", "lead__lead_magnet"]
    readonly_fields = ["lead", "token_hash", "expires_at", "max_uses", "use_count", "created_at", "last_used_at"]

    def has_add_permission(self, request):
        return False


@admin.register(LeadMagnetEvent)
class LeadMagnetEventAdmin(ModelAdmin):
    list_display = ["event_type", "lead_magnet", "source", "created_at"]
    list_filter = ["event_type", "lead_magnet", "source", "created_at"]
    date_hierarchy = "created_at"
    readonly_fields = ["event_type", "lead_magnet", "source", "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

