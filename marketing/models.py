import hashlib
import secrets
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import F
from django.utils import timezone
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateLeadMagnetStorage(FileSystemStorage):
    """
    Private file storage for lead magnet archives located outside static/ and public media/.
    Dynamically reads settings.PRIVATE_LEAD_MAGNETS_DIR so tests and Railway Volumes work seamlessly.
    """
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("base_url", None)
        super().__init__(*args, **kwargs)

    @property
    def location(self):
        raw_dir = getattr(
            settings,
            "PRIVATE_LEAD_MAGNETS_DIR",
            Path(settings.BASE_DIR) / "private_storage" / "lead_magnets",
        )
        path = Path(raw_dir).resolve()
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def url(self, name):
        # Never expose a public URL for private lead magnet archives
        return ""


private_lead_magnet_storage = PrivateLeadMagnetStorage()


def validate_zip_archive(file_obj):
    """
    Validates that an uploaded lead magnet file has a .zip extension and valid ZIP structure.
    """
    name = getattr(file_obj, "name", "")
    if not name.lower().endswith(".zip"):
        raise ValidationError("Seules les archives au format .zip sont acceptées.")

    try:
        pos = file_obj.tell()
    except Exception:
        pos = None

    try:
        file_obj.seek(0)
        if not zipfile.is_zipfile(file_obj):
            raise ValidationError("Le fichier envoyé n'est pas une archive ZIP valide.")
    finally:
        if pos is not None:
            try:
                file_obj.seek(pos)
            except Exception:
                pass


class NewsletterSubscriber(models.Model):
    STATUS_CHOICES = [
        ("subscribed", "Abonné"),
        ("unsubscribed", "Désabonné"),
    ]

    email = models.EmailField(unique=True, verbose_name="Adresse e-mail")
    first_name = models.CharField(max_length=80, blank=True, verbose_name="Prénom")
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="subscribed",
        verbose_name="Statut"
    )
    consent_given = models.BooleanField(
        default=True,
        verbose_name="Consentement explicite accordé"
    )
    consent_timestamp = models.DateTimeField(
        default=timezone.now,
        verbose_name="Date et heure du consentement"
    )
    consent_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name="Adresse IP du consentement"
    )
    source = models.CharField(
        max_length=80,
        default="website_form",
        verbose_name="Source du consentement"
    )
    unsubscribe_token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        verbose_name="Jeton de désinscription unique"
    )
    brevo_contact_id = models.CharField(
        max_length=80,
        blank=True,
        verbose_name="ID Contact Fournisseur (Brevo/MailerLite)"
    )
    is_synced = models.BooleanField(
        default=False,
        verbose_name="Synchronisé avec le fournisseur"
    )
    last_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Dernière synchronisation"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Inscrit le")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Mis à jour le")

    class Meta:
        verbose_name = "Abonné newsletter"
        verbose_name_plural = "Abonnés newsletter"
        ordering = ["-consent_timestamp"]

    def __str__(self):
        return f"{self.email} [{self.get_status_display()}]"

    def unsubscribe(self):
        self.status = "unsubscribed"
        self.save(update_fields=["status", "updated_at"])


class LeadMagnetLead(models.Model):
    """
    Prospect captured via a free downloadable resource (lead magnet).
    Strictly separates resource delivery from optional GDPR marketing consent.
    """
    email = models.EmailField(verbose_name="Adresse e-mail")
    lead_magnet = models.CharField(
        max_length=100,
        default="nextjs-studio-starter",
        db_index=True,
        verbose_name="Identifiant du lead magnet"
    )
    source = models.CharField(
        max_length=100,
        default="blog_template_nextjs",
        verbose_name="Source d'acquisition"
    )
    marketing_consent = models.BooleanField(
        default=False,
        verbose_name="Consentement marketing explicite"
    )
    marketing_consent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Date du consentement marketing"
    )
    marketing_consent_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name="Adresse IP preuve du consentement"
    )
    marketing_consent_text = models.CharField(
        max_length=350,
        blank=True,
        verbose_name="Texte de consentement accepté"
    )
    unsubscribed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Désinscrit marketing le"
    )
    request_count = models.PositiveIntegerField(
        default=1,
        verbose_name="Nombre de demandes"
    )
    last_requested_at = models.DateTimeField(
        default=timezone.now,
        verbose_name="Dernière demande le"
    )
    downloaded_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Dernier téléchargement le"
    )
    download_count = models.PositiveIntegerField(
        default=0,
        verbose_name="Nombre de téléchargements"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Créé le")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Mis à jour le")

    class Meta:
        verbose_name = "Prospect Lead Magnet"
        verbose_name_plural = "Prospects Lead Magnet"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["email", "lead_magnet"],
                name="unique_lead_per_email_and_magnet",
            )
        ]
        indexes = [
            models.Index(fields=["lead_magnet", "created_at"]),
            models.Index(fields=["marketing_consent"]),
        ]

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.email} ({self.lead_magnet})"

    def record_request(self):
        now = timezone.now()
        type(self).objects.filter(pk=self.pk).update(
            request_count=F("request_count") + 1,
            last_requested_at=now,
            updated_at=now,
        )
        self.refresh_from_db(fields=["request_count", "last_requested_at", "updated_at"])

    def record_download(self):
        now = timezone.now()
        type(self).objects.filter(pk=self.pk).update(
            downloaded_at=now,
            download_count=F("download_count") + 1,
            updated_at=now,
        )
        self.refresh_from_db(fields=["downloaded_at", "download_count", "updated_at"])


class LeadMagnetDownloadToken(models.Model):
    """
    Temporary, hashed, rate-limited download token associated with a LeadMagnetLead.
    Only the SHA-256 hash is stored in the database; the raw token is never persisted.
    """
    lead = models.ForeignKey(
        LeadMagnetLead,
        on_delete=models.CASCADE,
        related_name="download_tokens",
        verbose_name="Prospect"
    )
    token_hash = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        verbose_name="Empreinte SHA-256 du jeton"
    )
    expires_at = models.DateTimeField(verbose_name="Expire le")
    max_uses = models.PositiveSmallIntegerField(default=3, verbose_name="Nombre maximum d'utilisations")
    use_count = models.PositiveSmallIntegerField(default=0, verbose_name="Nombre d'utilisations")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Créé le")
    last_used_at = models.DateTimeField(null=True, blank=True, verbose_name="Dernière utilisation le")

    class Meta:
        verbose_name = "Jeton de téléchargement"
        verbose_name_plural = "Jetons de téléchargement"
        ordering = ["-created_at"]

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @classmethod
    def create_for_lead(cls, lead, ttl_hours: int = 24, max_uses: int = 3):
        raw_token = secrets.token_urlsafe(32)
        token_obj = cls.objects.create(
            lead=lead,
            token_hash=cls.hash_token(raw_token),
            expires_at=timezone.now() + timedelta(hours=ttl_hours),
            max_uses=max_uses,
        )
        return raw_token, token_obj

    @classmethod
    def get_valid_token(cls, raw_token: str):
        if not raw_token or len(raw_token) > 128:
            return None
        token_hash = cls.hash_token(raw_token)
        token_obj = cls.objects.select_related("lead").filter(token_hash=token_hash).first()
        if not token_obj:
            return None
        if not token_obj.is_valid:
            return None
        return token_obj

    @property
    def is_valid(self) -> bool:
        return timezone.now() < self.expires_at and self.use_count < self.max_uses

    def consume(self) -> bool:
        """
        Atomically increments use_count if and only if the token is still valid.
        Returns True on success, False if expired or exhausted.
        """
        now = timezone.now()
        updated = type(self).objects.filter(
            pk=self.pk,
            expires_at__gt=now,
            use_count__lt=F("max_uses"),
        ).update(
            use_count=F("use_count") + 1,
            last_used_at=now,
        )
        if updated:
            self.refresh_from_db(fields=["use_count", "last_used_at"])
            return True
        return False

    def __str__(self):
        return f"Token #{self.pk} ({self.lead.lead_magnet}) - {self.use_count}/{self.max_uses}"


class LeadMagnetResource(models.Model):
    """
    Admin-manageable private ZIP archive for a lead magnet (e.g., nextjs-studio-starter).
    Stored in PrivateLeadMagnetStorage outside public static/ and media/ URLs.
    """
    slug = models.SlugField(
        max_length=100,
        unique=True,
        default="nextjs-studio-starter",
        verbose_name="Identifiant (slug)"
    )
    title = models.CharField(
        max_length=200,
        default="Starter Kit Next.js — NOVA Studio",
        verbose_name="Nom de la ressource"
    )
    download_filename = models.CharField(
        max_length=120,
        default="nextjs-studio-starter.zip",
        verbose_name="Nom du fichier téléchargé"
    )
    archive_file = models.FileField(
        storage=private_lead_magnet_storage,
        upload_to="",
        blank=True,
        null=True,
        validators=[validate_zip_archive],
        verbose_name="Archive ZIP privée",
        help_text=(
            "Uploadez ici l'archive .zip (ex: nextjs-studio-starter.zip). "
            "Elle est stockée de manière privée et délivrée uniquement via jeton temporaire."
        ),
    )
    is_active = models.BooleanField(default=True, verbose_name="Téléchargement actif")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Créé le")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Mis à jour le")

    class Meta:
        verbose_name = "Fichier Lead Magnet (ZIP)"
        verbose_name_plural = "Fichiers Lead Magnet (ZIP)"
        ordering = ["slug"]

    def __str__(self):
        return f"{self.title} ({self.slug})"


class LeadMagnetEvent(models.Model):
    """
    Privacy-first conversion funnel event for lead magnets.
    Stores ZERO PII (no email, no IP, no presigned URL).
    Explicitly distinguishes UI interactions from server-served downloads.
    """
    EVENT_BLOCK_VIEWED = "block_viewed"
    EVENT_CTA_CLICKED = "cta_clicked"
    EVENT_FORM_SUBMITTED = "form_submitted"
    EVENT_DOWNLOAD_SERVED = "download_served"

    EVENT_CHOICES = [
        (EVENT_BLOCK_VIEWED, "Affichage du bloc"),
        (EVENT_CTA_CLICKED, "Clic sur le bouton"),
        (EVENT_FORM_SUBMITTED, "Soumission valide du formulaire"),
        (EVENT_DOWNLOAD_SERVED, "Téléchargement délivré par le serveur"),
    ]

    lead_magnet = models.CharField(
        max_length=100,
        default="nextjs-studio-starter",
        db_index=True,
        verbose_name="Lead magnet"
    )
    source = models.CharField(
        max_length=100,
        default="blog_template_nextjs",
        verbose_name="Source"
    )
    event_type = models.CharField(
        max_length=32,
        choices=EVENT_CHOICES,
        db_index=True,
        verbose_name="Type d'événement"
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Date")

    class Meta:
        verbose_name = "Événement Lead Magnet"
        verbose_name_plural = "Conversions Lead Magnet"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["lead_magnet", "event_type", "created_at"]),
        ]

    def __str__(self):
        return f"{self.get_event_type_display()} — {self.lead_magnet} ({self.source})"
