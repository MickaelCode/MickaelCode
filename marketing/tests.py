import io
import smtplib
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from blog.models import Post
from marketing.models import (
    LeadMagnetDownloadToken,
    LeadMagnetEvent,
    LeadMagnetLead,
    LeadMagnetResource,
    NewsletterSubscriber,
)

User = get_user_model()


class MarketingTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_subscribe_success_with_consent(self):
        url = reverse("marketing:subscribe")
        response = self.client.post(url, {
            "email": "subscriber@example.com",
            "consent": "on",
            "source": "unit_test"
        }, follow=True)
        self.assertEqual(response.status_code, 200)

        subscriber = NewsletterSubscriber.objects.filter(email="subscriber@example.com").first()
        self.assertIsNotNone(subscriber)
        self.assertEqual(subscriber.status, "subscribed")
        self.assertTrue(subscriber.consent_given)

    def test_subscribe_without_consent_fails(self):
        url = reverse("marketing:subscribe")
        response = self.client.post(url, {
            "email": "noconsent@example.com",
            # consent omitted
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(NewsletterSubscriber.objects.filter(email="noconsent@example.com").exists())

    def test_unsubscribe_via_token(self):
        subscriber = NewsletterSubscriber.objects.create(
            email="unsub@example.com",
            status="subscribed",
            consent_given=True
        )
        url = reverse("marketing:unsubscribe_token", kwargs={"token": subscriber.unsubscribe_token})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        subscriber.refresh_from_db()
        self.assertEqual(subscriber.status, "unsubscribed")

    def test_unsubscribe_via_form(self):
        subscriber = NewsletterSubscriber.objects.create(
            email="form_unsub@example.com",
            status="subscribed",
            consent_given=True
        )
        url = reverse("marketing:unsubscribe_view")
        response = self.client.post(url, {"email": "form_unsub@example.com"})
        self.assertEqual(response.status_code, 200)

        subscriber.refresh_from_db()
        self.assertEqual(subscriber.status, "unsubscribed")


class LeadMagnetTests(TestCase):
    def setUp(self):
        cache.clear()
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.private_dir = Path(self._tmp_dir.name)
        self.archive_path = self.private_dir / "nextjs-studio-starter.zip"
        with zipfile.ZipFile(self.archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("nextjs-studio-starter/package.json", '{"name": "nextjs-studio-starter"}')
            zf.writestr("nextjs-studio-starter/README.md", "# Next.js Studio Starter\n")

        self._override = override_settings(
            PRIVATE_LEAD_MAGNETS_DIR=self.private_dir,
            LEAD_MAGNET_USE_R2=False,
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        )
        self._override.enable()

    def tearDown(self):
        self._override.disable()
        self._tmp_dir.cleanup()
        cache.clear()
        super().tearDown()

    # 1. Affichage du formulaire
    def test_starter_kit_landing_page_displays_form_and_gdpr_notice(self):
        url = reverse("starter_kit_nextjs")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="lead-magnet-capture-form"')
        self.assertContains(response, "Crée ton premier site professionnel avec l’IA")
        self.assertContains(response, "Télécharger gratuitement le template")
        self.assertContains(response, "politique de confidentialité")
        # Checkbox must NOT be checked by default
        self.assertNotContains(response, 'id="lead-magnet-marketing-consent" checked')

    # 2. Rejet d'une adresse email invalide + honeypot
    def test_invalid_email_is_rejected(self):
        url = reverse("marketing:lead_magnet_request")
        response = self.client.post(url, {
            "email": "not-an-email",
            "lead_magnet": "nextjs-studio-starter",
            "source": "blog_template_nextjs",
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(LeadMagnetLead.objects.count(), 0)

        ajax_resp = self.client.post(
            url,
            {"email": "bad@", "lead_magnet": "nextjs-studio-starter"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(ajax_resp.status_code, 400)
        self.assertFalse(ajax_resp.json()["ok"])

    def test_honeypot_blocks_bots(self):
        url = reverse("marketing:lead_magnet_request")
        response = self.client.post(url, {
            "email": "bot@example.com",
            "website_url": "http://spam.example.com",
            "lead_magnet": "nextjs-studio-starter",
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(LeadMagnetLead.objects.count(), 0)

    # 3 & 6. Enregistrement nouveau prospect SANS consentement implicite
    def test_new_lead_created_without_implicit_marketing_consent(self):
        url = reverse("marketing:lead_magnet_request")
        response = self.client.post(
            url,
            {
                "email": "  Jean.Dupont@Example.COM  ",
                "lead_magnet": "nextjs-studio-starter",
                "source": "blog_template_nextjs",
                # marketing_consent intentionally omitted
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["email_sent"])
        self.assertTrue(data["archive_available"])
        self.assertIn("/marketing/lead-magnet/download/", data["download_url"])

        lead = LeadMagnetLead.objects.get(email="jean.dupont@example.com")
        self.assertEqual(lead.lead_magnet, "nextjs-studio-starter")
        self.assertEqual(lead.source, "blog_template_nextjs")
        self.assertFalse(lead.marketing_consent)
        self.assertIsNone(lead.marketing_consent_at)
        self.assertEqual(lead.marketing_consent_text, "")
        # Must NOT auto-subscribe to marketing newsletter
        self.assertFalse(NewsletterSubscriber.objects.filter(email="jean.dupont@example.com").exists())
        # Transactional email with download link was sent
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(data["download_url"], mail.outbox[0].body)

    # 4 & 5. Consentement marketing explicite + non-duplication + non-écrasement du consentement
    def test_marketing_consent_persisted_and_never_downgraded_on_repeat_request(self):
        url = reverse("marketing:lead_magnet_request")
        resp1 = self.client.post(
            url,
            {
                "email": "optin@example.com",
                "marketing_consent": "on",
                "lead_magnet": "nextjs-studio-starter",
                "source": "blog_template_nextjs",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp1.status_code, 200)
        lead = LeadMagnetLead.objects.get(email="optin@example.com")
        self.assertTrue(lead.marketing_consent)
        self.assertIsNotNone(lead.marketing_consent_at)
        self.assertNotEqual(lead.marketing_consent_text, "")
        self.assertTrue(NewsletterSubscriber.objects.filter(email="optin@example.com", status="subscribed").exists())

        # Second submission WITHOUT checking marketing_consent:
        # Must NOT create a duplicate row AND must NOT overwrite marketing_consent=True to False
        resp2 = self.client.post(
            url,
            {
                "email": "OPTIN@example.com",
                "lead_magnet": "nextjs-studio-starter",
                "source": "landing_starter_kit_nextjs",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(resp2.json()["already_registered"])
        self.assertEqual(LeadMagnetLead.objects.filter(email="optin@example.com").count(), 1)

        lead.refresh_from_db()
        self.assertTrue(lead.marketing_consent)
        self.assertIsNotNone(lead.marketing_consent_at)
        self.assertEqual(lead.request_count, 2)
        self.assertIsNotNone(lead.last_requested_at)

        # Unsubscribing via newsletter token must also update LeadMagnetLead.unsubscribed_at
        subscriber = NewsletterSubscriber.objects.get(email="optin@example.com")
        unsub_resp = self.client.get(
            reverse("marketing:unsubscribe_token", kwargs={"token": subscriber.unsubscribe_token})
        )
        self.assertEqual(unsub_resp.status_code, 200)
        lead.refresh_from_db()
        self.assertFalse(lead.marketing_consent)
        self.assertIsNotNone(lead.unsubscribed_at)

    # 7. Téléchargement sécurisé de la bonne archive + suivi + expiration/limite d'utilisations
    def test_download_valid_archive_and_enforce_token_limits(self):
        url = reverse("marketing:lead_magnet_request")
        resp = self.client.post(
            url,
            {"email": "downloader@example.com", "lead_magnet": "nextjs-studio-starter"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        download_url = resp.json()["download_url"]

        dl = self.client.get(download_url)
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl["Content-Type"], "application/zip")
        self.assertIn('filename="nextjs-studio-starter.zip"', dl["Content-Disposition"])
        self.assertIn("noindex", dl["X-Robots-Tag"])
        self.assertIn("no-store", dl["Cache-Control"])

        body = b"".join(dl.streaming_content)
        with zipfile.ZipFile(io.BytesIO(body), "r") as zf:
            self.assertIn("nextjs-studio-starter/package.json", zf.namelist())

        lead = LeadMagnetLead.objects.get(email="downloader@example.com")
        self.assertEqual(lead.download_count, 1)
        self.assertIsNotNone(lead.downloaded_at)

        # Exhaust remaining 2 uses (default max_uses=3), then 4th attempt returns 410 Gone
        for _ in range(2):
            r = self.client.get(download_url)
            self.assertEqual(r.status_code, 200)
            b"".join(r.streaming_content)

        exhausted = self.client.get(download_url)
        self.assertEqual(exhausted.status_code, 410)

        # Expired token also returns 410 Gone
        raw_expired, expired_obj = LeadMagnetDownloadToken.create_for_lead(lead, ttl_hours=1, max_uses=3)
        LeadMagnetDownloadToken.objects.filter(pk=expired_obj.pk).update(
            expires_at=timezone.now() - timedelta(minutes=5)
        )
        exp_resp = self.client.get(reverse("marketing:lead_magnet_download", kwargs={"token": raw_expired}))
        self.assertEqual(exp_resp.status_code, 410)

    def test_missing_archive_returns_503_without_leaking_paths(self):
        self.archive_path.unlink()
        url = reverse("marketing:lead_magnet_request")
        resp = self.client.post(
            url,
            {"email": "nozip@example.com", "lead_magnet": "nextjs-studio-starter"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        # Must NOT announce a successful download when archive is unavailable
        self.assertEqual(resp.status_code, 503)
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertFalse(data["archive_available"])
        self.assertNotIn(str(self.private_dir), data["error"])
        dl = self.client.get(data["download_url"])
        self.assertEqual(dl.status_code, 503)
        self.assertNotIn(str(self.private_dir), dl.content.decode("utf-8"))

    # 8. Refus des chemins arbitraires / traversée de répertoires
    def test_arbitrary_paths_and_unknown_magnets_are_rejected(self):
        req_url = reverse("marketing:lead_magnet_request")
        bad_slug_resp = self.client.post(req_url, {
            "email": "attacker@example.com",
            "lead_magnet": "../../.env",
        })
        self.assertEqual(bad_slug_resp.status_code, 400)
        self.assertEqual(LeadMagnetLead.objects.count(), 0)

        # Direct path traversal attempts on download endpoint
        for bad_path in [
            "/marketing/lead-magnet/download/../../.env/",
            "/marketing/lead-magnet/download/..%2F..%2Fconfig%2Fsettings.py/",
            "/marketing/lead-magnet/download/nonexistent-token-1234567890/",
        ]:
            resp = self.client.get(bad_path)
            self.assertEqual(resp.status_code, 404)

    # 9. Absence d'accès public direct au fichier privé
    def test_private_archive_is_not_publicly_accessible(self):
        for public_path in [
            "/static/nextjs-studio-starter.zip",
            "/media/nextjs-studio-starter.zip",
            "/media/_private_lead_magnets/nextjs-studio-starter.zip",
            "/media/.hidden/nextjs-studio-starter.zip",
            "/private_storage/lead_magnets/nextjs-studio-starter.zip",
        ]:
            resp = self.client.get(public_path)
            self.assertEqual(resp.status_code, 404)

    def test_admin_resource_zip_upload_and_validation(self):
        # Remove default archive so only the admin-uploaded file is used
        self.archive_path.unlink()
        resource = LeadMagnetResource.objects.get(slug="nextjs-studio-starter")

        # Reject non-ZIP file
        bad_file = SimpleUploadedFile("fake.zip", b"not a real zip", content_type="application/zip")
        resource.archive_file = bad_file
        with self.assertRaises(ValidationError):
            resource.full_clean()

        # Accept genuine ZIP uploaded via admin model
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("nextjs-studio-starter/package.json", '{"name":"admin-uploaded"}')
        valid_zip = SimpleUploadedFile("uploaded_starter.zip", buf.getvalue(), content_type="application/zip")

        resource.archive_file = valid_zip
        resource.full_clean()
        resource.save()

        # Verify download delivers the admin-uploaded ZIP with canonical filename
        resp = self.client.post(
            reverse("marketing:lead_magnet_request"),
            {"email": "adminupload@example.com", "lead_magnet": "nextjs-studio-starter"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["archive_available"])

        dl = self.client.get(resp.json()["download_url"])
        self.assertEqual(dl.status_code, 200)
        self.assertIn('filename="nextjs-studio-starter.zip"', dl["Content-Disposition"])
        content = b"".join(dl.streaming_content)
        with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
            self.assertIn("admin-uploaded", zf.read("nextjs-studio-starter/package.json").decode("utf-8"))

    # 10. Limitation des requêtes abusives (Rate limiting -> 429)
    def test_lead_magnet_request_rate_limiting_triggers_429(self):
        url = reverse("marketing:lead_magnet_request")
        for i in range(10):
            r = self.client.post(
                url,
                {"email": f"user{i}@example.com", "lead_magnet": "nextjs-studio-starter"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(r.status_code, 200)

        r11 = self.client.post(
            url,
            {"email": "user11@example.com", "lead_magnet": "nextjs-studio-starter"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r11.status_code, 429)
        self.assertFalse(r11.json()["ok"])

    # 11. Comportement en cas d'erreur d'envoi d'email (ne bloque pas le téléchargement, ne simule pas un succès email)
    def test_smtp_failure_still_allows_download_and_reports_email_not_sent(self):
        url = reverse("marketing:lead_magnet_request")
        with patch("django.core.mail.EmailMessage.send", side_effect=smtplib.SMTPException("SMTP blocked")):
            resp = self.client.post(
                url,
                {"email": "smtpfail@example.com", "lead_magnet": "nextjs-studio-starter"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertFalse(data["email_sent"])
        self.assertIn("temporairement indisponible", data["message"])

        # Download must still work immediately
        dl = self.client.get(data["download_url"])
        self.assertEqual(dl.status_code, 200)
        b"".join(dl.streaming_content)

    # Progressive non-JS HTML POST -> PRG confirmation page (no PII in URL/page, noindex)
    def test_standard_html_post_redirects_to_noindex_confirmation_without_pii(self):
        url = reverse("marketing:lead_magnet_request")
        resp = self.client.post(url, {
            "email": "nojs@example.com",
            "lead_magnet": "nextjs-studio-starter",
            "source": "landing_starter_kit_nextjs",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("marketing:lead_magnet_confirmation"))
        self.assertNotIn("nojs@example.com", resp.url)

        confirm = self.client.get(resp.url)
        self.assertEqual(confirm.status_code, 200)
        self.assertIn("noindex", confirm["X-Robots-Tag"])
        self.assertNotContains(confirm, "nojs@example.com")
        self.assertContains(confirm, "Créer et mettre en ligne son site professionnel avec l'IA et Next.js")

    # 12. Intégration de l'article de blog en brouillon et de son formulaire embarqué
    def test_blog_draft_article_command_and_embedded_form(self):
        staff = User.objects.create_user(
            username="MickaelCode",
            email="admin@mickaelcode.com",
            password="StrongPassword123!",
            is_staff=True,
            is_superuser=True,
        )
        call_command("create_nextjs_starter_article")

        post = Post.objects.get(slug="template-nextjs-gratuit")
        self.assertEqual(post.status, "draft")
        self.assertEqual(post.category.name, "Développement web")
        self.assertTrue(post.tags.filter(name="Next.js").exists())

        detail_url = post.get_absolute_url()
        # Anonymous users cannot view draft
        self.assertEqual(self.client.get(detail_url).status_code, 404)

        # Staff preview shows rendered Markdown + embedded form (no raw placeholder)
        self.client.force_login(staff)
        staff_resp = self.client.get(detail_url)
        self.assertEqual(staff_resp.status_code, 200)
        self.assertContains(staff_resp, 'id="lead-magnet-capture-form"')
        self.assertNotContains(staff_resp, "[EMPLACEMENT DU FORMULAIRE DE TÉLÉCHARGEMENT]")
        self.assertContains(staff_resp, "Télécharger gratuitement le template")

    def test_privacy_first_conversion_events_funnel(self):
        event_url = reverse("marketing:lead_magnet_event")
        # Valid UI events (block_viewed, cta_clicked) return 204 and store zero PII
        for ev_type in ("block_viewed", "cta_clicked"):
            r = self.client.post(event_url, {
                "event_type": ev_type,
                "lead_magnet": "nextjs-studio-starter",
                "source": "blog_template_nextjs",
            })
            self.assertEqual(r.status_code, 204)

        # Invalid event type rejected with 400
        bad = self.client.post(event_url, {
            "event_type": "download_served",
            "lead_magnet": "nextjs-studio-starter",
        })
        self.assertEqual(bad.status_code, 400)

        # Valid form submit + download records form_submitted & download_served server-side
        cap = self.client.post(
            reverse("marketing:lead_magnet_request"),
            {"email": "funnel@example.com", "lead_magnet": "nextjs-studio-starter", "source": "blog_template_nextjs"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(cap.status_code, 200)
        dl = self.client.get(cap.json()["download_url"])
        self.assertEqual(dl.status_code, 200)
        b"".join(dl.streaming_content)

        types = set(LeadMagnetEvent.objects.values_list("event_type", flat=True))
        self.assertEqual(types, {"block_viewed", "cta_clicked", "form_submitted", "download_served"})

    # 13. Admin permissions & CSV export
    def test_admin_lead_magnet_csv_export_protected_and_safe(self):
        LeadMagnetLead.objects.create(
            email="csvlead@example.com",
            lead_magnet="nextjs-studio-starter",
            source="=HYPERLINK(\"http://evil\")",
            marketing_consent=True,
            marketing_consent_at=timezone.now(),
        )
        changelist_url = reverse("admin:marketing_leadmagnetlead_changelist")
        # Anonymous redirected to admin login
        self.assertEqual(self.client.get(changelist_url).status_code, 302)

        staff = User.objects.create_user(
            username="admin_csv",
            email="admin_csv@example.com",
            password="StrongPassword123!",
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_login(staff)
        resp = self.client.post(changelist_url, {
            "action": "export_as_csv",
            "_selected_action": [str(LeadMagnetLead.objects.first().pk)],
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        csv_text = resp.content.decode("utf-8-sig")
        self.assertIn("csvlead@example.com", csv_text)
        # Formula injection neutralized with leading apostrophe
        self.assertIn("'=HYPERLINK", csv_text)

    # 14. Archive packaging command excludes dangerous files
    def test_build_lead_magnet_zip_excludes_secrets_and_node_modules(self):
        with tempfile.TemporaryDirectory() as src_tmp:
            src = Path(src_tmp) / "nextjs-studio-starter"
            (src / "node_modules" / "pkg").mkdir(parents=True)
            (src / ".git").mkdir(parents=True)
            (src / "src").mkdir(parents=True)
            (src / "package.json").write_text('{"name":"nextjs-studio-starter"}', encoding="utf-8")
            (src / "README.md").write_text("# Starter\n", encoding="utf-8")
            (src / "LICENSE").write_text("MIT\n", encoding="utf-8")
            (src / "src" / "page.tsx").write_text("export default function Page() { return null; }\n", encoding="utf-8")
            (src / ".env").write_text("SECRET_KEY=topsecret\n", encoding="utf-8")
            (src / ".env.local").write_text("API_KEY=secret\n", encoding="utf-8")
            (src / "private.key").write_text("PRIVATE KEY\n", encoding="utf-8")
            (src / "node_modules" / "pkg" / "index.js").write_text("module.exports = {};\n", encoding="utf-8")
            (src / ".git" / "config").write_text("[core]\n", encoding="utf-8")

            self.archive_path.unlink()
            call_command("build_lead_magnet_zip", str(src))

            self.assertTrue(self.archive_path.is_file())
            with zipfile.ZipFile(self.archive_path, "r") as zf:
                self.assertIsNone(zf.testzip())
                names = set(zf.namelist())
                self.assertIn("nextjs-studio-starter/package.json", names)
                self.assertIn("nextjs-studio-starter/README.md", names)
                self.assertIn("nextjs-studio-starter/src/page.tsx", names)
                for forbidden in [
                    "nextjs-studio-starter/.env",
                    "nextjs-studio-starter/.env.local",
                    "nextjs-studio-starter/private.key",
                    "nextjs-studio-starter/node_modules/pkg/index.js",
                    "nextjs-studio-starter/.git/config",
                ]:
                    self.assertNotIn(forbidden, names)


class CloudflareR2LeadMagnetTests(TestCase):
    def setUp(self):
        cache.clear()
        self.r2_settings = {
            "R2_ACCOUNT_ID": "testaccount123456",
            "R2_ACCESS_KEY_ID": "test_r2_access_key_secret_check",
            "R2_SECRET_ACCESS_KEY": "test_r2_secret_key_never_expose",
            "R2_BUCKET_NAME": "mickaelcode-lead-magnets",
            "LEAD_MAGNET_R2_BUCKET_NAME": "mickaelcode-lead-magnets",
            "R2_DOWNLOAD_OBJECT_KEY": "nextjs-studio-starter.zip",
            "R2_PRESIGNED_URL_TTL": 300,
            "R2_ENDPOINT": "https://testaccount123456.r2.cloudflarestorage.com",
            "R2_ENDPOINT_URL": "https://testaccount123456.r2.cloudflarestorage.com",
            "LEAD_MAGNET_USE_R2": True,
            "LEAD_MAGNET_SIGNED_URL_EXPIRY_SECONDS": 300,
            "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
        }

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_r2_config_derives_endpoint_and_rejects_placeholders_or_http(self):
        from marketing.lead_magnets import get_r2_config, is_r2_lead_magnet_enabled

        # Auto-derives endpoint from R2_ACCOUNT_ID when R2_ENDPOINT is empty
        with override_settings(
            R2_ACCOUNT_ID="acct999",
            R2_ACCESS_KEY_ID="key",
            R2_SECRET_ACCESS_KEY="secret",
            R2_BUCKET_NAME="mickaelcode-lead-magnets",
            LEAD_MAGNET_R2_BUCKET_NAME="",
            R2_ENDPOINT="",
            R2_ENDPOINT_URL="",
            LEAD_MAGNET_USE_R2=None,
        ):
            cfg = get_r2_config()
            self.assertIsNotNone(cfg)
            self.assertEqual(cfg["bucket"], "mickaelcode-lead-magnets")
            self.assertEqual(cfg["endpoint"], "https://acct999.r2.cloudflarestorage.com")
            self.assertTrue(is_r2_lead_magnet_enabled())

        # Rejects unreplaced placeholder endpoint
        with override_settings(
            **{**self.r2_settings, "R2_ENDPOINT": "https://<ACCOUNT_ID>.r2.cloudflarestorage.com"}
        ):
            self.assertIsNone(get_r2_config())

        # Rejects insecure non-HTTPS endpoint
        with override_settings(
            **{**self.r2_settings, "R2_ENDPOINT": "http://testaccount123456.r2.cloudflarestorage.com"}
        ):
            self.assertIsNone(get_r2_config())

    def test_r2_signed_url_delivery_after_email_capture(self):
        from unittest.mock import MagicMock

        mock_client = MagicMock()
        mock_client.head_object.return_value = {"ContentLength": 5900000}
        signed_url = (
            "https://testaccount123456.r2.cloudflarestorage.com/mickaelcode-lead-magnets/"
            "nextjs-studio-starter.zip?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=120"
        )
        mock_client.generate_presigned_url.return_value = signed_url

        with override_settings(**self.r2_settings), patch(
            "marketing.lead_magnets._get_r2_client", return_value=mock_client
        ):
            # 1. Capture email via form endpoint
            capture = self.client.post(
                reverse("marketing:lead_magnet_request"),
                {
                    "email": "r2user@example.com",
                    "lead_magnet": "nextjs-studio-starter",
                    "source": "landing_starter_kit_nextjs",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(capture.status_code, 200)
            payload = capture.json()
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["archive_available"])

            # 2. Download via temporary token endpoint -> redirects to short-lived signed R2 URL
            dl = self.client.get(payload["download_url"])
            self.assertEqual(dl.status_code, 302)
            self.assertEqual(dl["Location"], signed_url)
            self.assertIn("noindex", dl["X-Robots-Tag"])
            self.assertIn("no-store", dl["Cache-Control"])

            mock_client.head_object.assert_called_with(
                Bucket="mickaelcode-lead-magnets",
                Key="nextjs-studio-starter.zip",
            )
            mock_client.generate_presigned_url.assert_called_once_with(
                "get_object",
                Params={
                    "Bucket": "mickaelcode-lead-magnets",
                    "Key": "nextjs-studio-starter.zip",
                    "ResponseContentDisposition": 'attachment; filename="nextjs-studio-starter.zip"',
                    "ResponseContentType": "application/zip",
                },
                ExpiresIn=300,
            )

            lead = LeadMagnetLead.objects.get(email="r2user@example.com")
            self.assertEqual(lead.download_count, 1)
            self.assertIsNotNone(lead.downloaded_at)

    def test_r2_custom_object_key_and_configurable_ttl_and_no_log_leak(self):
        from unittest.mock import MagicMock

        mock_client = MagicMock()
        mock_client.head_object.return_value = {"ContentLength": 4200000}
        signed_url = "https://testaccount123456.r2.cloudflarestorage.com/mickaelcode-lead-magnets/releases/v1/nextjs-studio-starter.zip?X-Amz-Expires=180"
        mock_client.generate_presigned_url.return_value = signed_url

        custom_settings = {
            **self.r2_settings,
            "R2_DOWNLOAD_OBJECT_KEY": "releases/v1/nextjs-studio-starter.zip",
            "R2_PRESIGNED_URL_TTL": 180,
        }
        with override_settings(**custom_settings), patch(
            "marketing.lead_magnets._get_r2_client", return_value=mock_client
        ):
            capture = self.client.post(
                reverse("marketing:lead_magnet_request"),
                {"email": "customkey@example.com", "lead_magnet": "nextjs-studio-starter"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(capture.status_code, 200)
            dl = self.client.get(capture.json()["download_url"])
            self.assertEqual(dl.status_code, 302)
            mock_client.head_object.assert_called_with(
                Bucket="mickaelcode-lead-magnets",
                Key="releases/v1/nextjs-studio-starter.zip",
            )
            mock_client.generate_presigned_url.assert_called_once_with(
                "get_object",
                Params={
                    "Bucket": "mickaelcode-lead-magnets",
                    "Key": "releases/v1/nextjs-studio-starter.zip",
                    "ResponseContentDisposition": 'attachment; filename="nextjs-studio-starter.zip"',
                    "ResponseContentType": "application/zip",
                },
                ExpiresIn=180,
            )

    def test_r2_missing_config_fails_cleanly_without_claiming_success_or_leaking_secrets(self):
        incomplete = {
            **self.r2_settings,
            "R2_ACCESS_KEY_ID": "",
            "R2_SECRET_ACCESS_KEY": "",
            "LEAD_MAGNET_USE_R2": True,
        }
        with override_settings(**incomplete), self.assertLogs("marketing.lead_magnets", level="WARNING") as logs:
            resp = self.client.post(
                reverse("marketing:lead_magnet_request"),
                {"email": "missingcfg@example.com", "lead_magnet": "nextjs-studio-starter"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(resp.status_code, 503)
            self.assertFalse(resp.json()["ok"])
            joined_logs = "\n".join(logs.output)
            self.assertNotIn("missingcfg@example.com", joined_logs)
            self.assertNotIn("test_r2_secret_key_never_expose", joined_logs)

    def test_non_sensitive_r2_defaults_and_empty_secrets(self):
        from django.conf import settings as django_settings
        from marketing.lead_magnets import get_r2_configuration_status, get_r2_presigned_ttl

        # Verify non-sensitive defaults are preconfigured out of the box
        self.assertEqual(django_settings.R2_ACCOUNT_ID, "00acfa9a8a9b6b9a660ac7150df58918")
        self.assertEqual(django_settings.R2_BUCKET_NAME, "mickaelcode-lead-magnets")
        self.assertEqual(django_settings.R2_DOWNLOAD_OBJECT_KEY, "nextjs-studio-starter.zip")
        self.assertEqual(django_settings.R2_PRESIGNED_URL_TTL, 300)
        self.assertEqual(
            django_settings.R2_ENDPOINT,
            "https://00acfa9a8a9b6b9a660ac7150df58918.r2.cloudflarestorage.com",
        )
        # Verify secrets are NEVER hardcoded in settings defaults
        self.assertEqual(django_settings.R2_ACCESS_KEY_ID, "")
        self.assertEqual(django_settings.R2_SECRET_ACCESS_KEY, "")

        # Verify status cleanly reports only the 2 missing secrets
        status = get_r2_configuration_status()
        self.assertFalse(status["is_complete"])
        self.assertEqual(status["missing"], ["R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"])

        # Verify all non-sensitive defaults remain overridable via settings/env
        with override_settings(
            R2_BUCKET_NAME="custom-bucket",
            LEAD_MAGNET_R2_BUCKET_NAME="custom-bucket",
            R2_PRESIGNED_URL_TTL=600,
        ):
            self.assertEqual(get_r2_configuration_status()["bucket"], "custom-bucket")
            self.assertEqual(get_r2_presigned_ttl(), 600)

    def test_partial_r2_secrets_detected_safely_without_breaking_site(self):
        from marketing.lead_magnets import get_r2_configuration_status

        partial = {
            **self.r2_settings,
            "R2_ACCESS_KEY_ID": "only_one_secret_key_set_12345",
            "R2_SECRET_ACCESS_KEY": "",
            "LEAD_MAGNET_USE_R2": False,
        }
        with override_settings(**partial):
            status = get_r2_configuration_status()
            self.assertFalse(status["is_complete"])
            self.assertTrue(status["has_partial_secrets"])
            self.assertEqual(status["missing"], ["R2_SECRET_ACCESS_KEY"])

            # Unrelated pages of the site remain 100% healthy
            for page_name in ("core:home", "core:about", "blog:post_list"):
                self.assertEqual(self.client.get(reverse(page_name)).status_code, 200)

            # Lead magnet endpoint fails closed cleanly (503) without leaking the partial key
            with self.assertLogs("marketing.lead_magnets", level="WARNING") as logs:
                resp = self.client.post(
                    reverse("marketing:lead_magnet_request"),
                    {"email": "partial@example.com", "lead_magnet": "nextjs-studio-starter"},
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                )
            self.assertEqual(resp.status_code, 503)
            self.assertFalse(resp.json()["ok"])
            self.assertNotIn("only_one_secret_key_set_12345", resp.content.decode("utf-8"))
            self.assertNotIn("only_one_secret_key_set_12345", "\n".join(logs.output))
            self.assertNotIn("partial@example.com", "\n".join(logs.output))

    def test_r2_permission_denied_and_missing_object_return_503_without_leaking_secrets(self):
        from unittest.mock import MagicMock
        from botocore.exceptions import ClientError

        for code, http_status in [("AccessDenied", 403), ("NoSuchKey", 404)]:
            cache.clear()
            mock_client = MagicMock()
            mock_client.head_object.side_effect = ClientError(
                {"Error": {"Code": code, "Message": "Denied"}, "ResponseMetadata": {"HTTPStatusCode": http_status}},
                "HeadObject",
            )

            with override_settings(**self.r2_settings), patch(
                "marketing.lead_magnets._get_r2_client", return_value=mock_client
            ):
                lead, _ = LeadMagnetLead.objects.get_or_create(
                    email=f"err_{code.lower()}@example.com",
                    lead_magnet="nextjs-studio-starter",
                )
                raw_token, token_obj = LeadMagnetDownloadToken.create_for_lead(lead, ttl_hours=1, max_uses=3)
                resp = self.client.get(reverse("marketing:lead_magnet_download", kwargs={"token": raw_token}))

                self.assertEqual(resp.status_code, 503)
                html = resp.content.decode("utf-8")
                self.assertNotIn("test_r2_access_key_secret_check", html)
                self.assertNotIn("test_r2_secret_key_never_expose", html)
                self.assertNotIn("testaccount123456", html)
                # Token must NOT be consumed when R2 delivery failed
                token_obj.refresh_from_db()
                self.assertEqual(token_obj.use_count, 0)

    def test_r2_upload_helper_sends_private_zip_without_public_acl(self):
        from unittest.mock import MagicMock
        from marketing.lead_magnets import upload_file_to_r2

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("nextjs-studio-starter/package.json", '{"name":"r2-test"}')
        buf.seek(0)

        mock_client = MagicMock()
        with override_settings(**self.r2_settings), patch(
            "marketing.lead_magnets._get_r2_client", return_value=mock_client
        ):
            ok = upload_file_to_r2("nextjs-studio-starter", buf)
            self.assertTrue(ok)
            mock_client.put_object.assert_called_once()
            kwargs = mock_client.put_object.call_args.kwargs
            self.assertEqual(kwargs["Bucket"], "mickaelcode-lead-magnets")
            self.assertEqual(kwargs["Key"], "nextjs-studio-starter.zip")
            self.assertEqual(kwargs["ContentType"], "application/zip")
            self.assertEqual(kwargs["ContentDisposition"], 'attachment; filename="nextjs-studio-starter.zip"')
            # Private bucket: NO public ACL may ever be passed
            self.assertNotIn("ACL", kwargs)

    def test_r2_secrets_never_exposed_in_frontend_or_responses(self):
        from unittest.mock import MagicMock

        mock_client = MagicMock()
        mock_client.head_object.return_value = {"ContentLength": 1024}

        with override_settings(**self.r2_settings), patch(
            "marketing.lead_magnets._get_r2_client", return_value=mock_client
        ):
            landing = self.client.get(reverse("starter_kit_nextjs"))
            self.assertEqual(landing.status_code, 200)
            body = landing.content.decode("utf-8")
            self.assertNotIn("test_r2_access_key_secret_check", body)
            self.assertNotIn("test_r2_secret_key_never_expose", body)
            self.assertNotIn("testaccount123456", body)
            self.assertNotIn("r2.cloudflarestorage.com", body)


