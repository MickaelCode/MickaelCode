import base64
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.storage import FileSystemStorage, default_storage, storages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils.functional import empty

from blog.admin import PostAdmin
from blog.models import Category, Post, Tag
from core.storage import CloudflareR2MediaStorage, normalize_public_domain

User = get_user_model()

# Valid 1x1 transparent PNG bytes (no external file dependency)
TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _temp_storage_settings(media_dir: str, media_url: str = "/media/"):
    return {
        "MEDIA_ROOT": Path(media_dir),
        "MEDIA_URL": media_url,
        "MEDIA_USE_R2": False,
        "STORAGES": {
            "default": {
                "BACKEND": "django.core.files.storage.FileSystemStorage",
                "OPTIONS": {
                    "location": media_dir,
                    "base_url": media_url,
                },
            },
            "staticfiles": settings.STORAGES["staticfiles"],
        },
    }


class BlogTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user(username="author", email="author@example.com", password="pass")
        self.category = Category.objects.create(name="Django", slug="django")
        self.tag = Tag.objects.create(name="Web", slug="web")

        self.published_post = Post.objects.create(
            title="Article Public",
            slug="article-public",
            excerpt="Extrait article public",
            content_markdown="## Titre Markdown\n\nVoici du texte avec du `code inline` et <script>alert('bad');</script>",
            author=self.author,
            category=self.category,
            status="published"
        )
        self.published_post.tags.add(self.tag)

        self.draft_post = Post.objects.create(
            title="Article Brouillon",
            slug="article-brouillon",
            excerpt="Brouillon",
            content_markdown="Contenu secret",
            author=self.author,
            status="draft"
        )

    def test_post_list_displays_published_posts(self):
        response = self.client.get(reverse("blog:post_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Article Public")
        self.assertNotContains(response, "Article Brouillon")

    def test_published_post_detail(self):
        response = self.client.get(reverse("blog:post_detail", kwargs={"slug": "article-public"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Article Public")
        self.assertContains(response, "Titre Markdown")

    def test_markdown_sanitizer_removes_scripts(self):
        rendered = self.published_post.render_markdown()
        self.assertNotIn("<script>", rendered)
        self.assertIn("<code>code inline</code>", rendered)

    def test_draft_post_forbidden_for_anonymous_users(self):
        response = self.client.get(reverse("blog:post_detail", kwargs={"slug": "article-brouillon"}))
        self.assertEqual(response.status_code, 404)

    def test_draft_post_accessible_by_staff(self):
        self.author.is_staff = True
        self.author.save()
        self.client.force_login(self.author)
        response = self.client.get(reverse("blog:post_detail", kwargs={"slug": "article-brouillon"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Article Brouillon")


class BlogMediaPersistenceTests(TestCase):
    """
    Isolated tests validating durable blog media handling across restarts,
    edits, Markdown inline images, Cloudflare R2 storage config, admin diagnostics,
    and idempotent migration without touching production or local real media files.
    """

    def setUp(self):
        self.author = User.objects.create_user(
            username="media_author",
            email="media_author@example.com",
            password="pass",
            is_staff=True,
        )
        self.category = Category.objects.create(name="IA & Web", slug="ia-web")
        self.factory = RequestFactory()

    def _make_png(self, filename="cover.png"):
        return SimpleUploadedFile(filename, TINY_PNG_BYTES, content_type="image/png")

    def test_1_uploaded_image_survives_simulated_app_restart(self):
        """1. Une image téléversée reste accessible après le redémarrage de l'application."""
        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post = Post.objects.create(
                    title="Article Persistant",
                    slug="article-persistant",
                    excerpt="Extrait",
                    content_markdown="Contenu",
                    author=self.author,
                    category=self.category,
                    status="published",
                    cover_image=self._make_png("persistant.png"),
                )
                saved_name = post.cover_image.name
                saved_url = post.cover_image.url

                # Simulate application restart: clear cached storage instances & re-query DB
                storages._storages.clear()
                default_storage._wrapped = empty
                reloaded_post = Post.objects.get(pk=post.pk)

                self.assertEqual(reloaded_post.cover_image.name, saved_name)
                self.assertTrue(reloaded_post.cover_image_exists())

                response = self.client.get(saved_url)
                try:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(b"".join(response.streaming_content), TINY_PNG_BYTES)
                finally:
                    response.close()

    def test_2_new_article_can_receive_uploaded_cover_image(self):
        """2. Un nouvel article peut recevoir une image."""
        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post = Post.objects.create(
                    title="Nouvel Article Avec Image",
                    slug="nouvel-article-avec-image",
                    excerpt="Extrait image",
                    content_markdown="Texte",
                    author=self.author,
                    category=self.category,
                    status="published",
                    cover_image=self._make_png("nouvelle.png"),
                )
                self.assertTrue(post.cover_image.name.startswith("blog/"))
                self.assertTrue(post.cover_image_exists())

                list_resp = self.client.get(reverse("blog:post_list"))
                self.assertEqual(list_resp.status_code, 200)
                self.assertContains(list_resp, post.cover_image.url)

                detail_resp = self.client.get(post.get_absolute_url())
                self.assertEqual(detail_resp.status_code, 200)
                self.assertContains(detail_resp, post.cover_image.url)

    def test_3_existing_image_persists_after_text_update(self):
        """3. Une image existante reste associée à son article après une modification de texte."""
        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post = Post.objects.create(
                    title="Titre Initial",
                    slug="titre-initial",
                    excerpt="Extrait initial",
                    content_markdown="Contenu initial",
                    author=self.author,
                    status="published",
                    cover_image=self._make_png("stable.png"),
                )
                original_name = post.cover_image.name
                original_path = Path(tmp_media) / original_name
                self.assertTrue(original_path.is_file())

                post.title = "Titre Modifié"
                post.excerpt = "Nouvel extrait"
                post.content_markdown = "## Contenu mis à jour"
                post.save()

                refreshed = Post.objects.get(pk=post.pk)
                self.assertEqual(refreshed.cover_image.name, original_name)
                self.assertTrue(refreshed.cover_image_exists())
                self.assertTrue(original_path.is_file())

    def test_4_simulated_code_deploy_preserves_image_references(self):
        """4. Un déploiement du code ne modifie pas les références des images."""
        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post = Post.objects.create(
                    title="Article Déployé",
                    slug="article-deploye",
                    excerpt="Extrait",
                    content_markdown="Contenu",
                    author=self.author,
                    status="published",
                    cover_image=self._make_png("deploy.png"),
                )
                ref_before = post.cover_image.name

                # Run read-only audit command + reset storage backend (simulating new container boot)
                out = StringIO()
                call_command("audit_and_migrate_media", stdout=out)
                storages._storages.clear()
                default_storage._wrapped = empty

                post.refresh_from_db()
                self.assertEqual(post.cover_image.name, ref_before)
                self.assertIn("[OK]", out.getvalue())

    def test_5_markdown_inline_images_work_locally_and_with_r2_cdn(self):
        """5. Les images intégrées au contenu Markdown continuent de fonctionner."""
        post = Post.objects.create(
            title="Article Markdown Images",
            slug="article-markdown-images",
            excerpt="Extrait",
            content_markdown=(
                "Voici une capture : ![Capture](/media/blog/2026/12/capture.png)\n\n"
                "<script>alert('xss')</script>"
            ),
            author=self.author,
            status="published",
        )
        self.assertEqual(post.extract_markdown_media_paths(), ["blog/2026/12/capture.png"])

        with override_settings(MEDIA_URL="/media/"):
            html_local = post.render_markdown()
            self.assertIn('src="/media/blog/2026/12/capture.png"', html_local)
            self.assertNotIn("<script>", html_local)

        with override_settings(MEDIA_URL="https://media.mickaelcode.com/"):
            html_r2 = post.render_markdown()
            self.assertIn('src="https://media.mickaelcode.com/blog/2026/12/capture.png"', html_r2)
            self.assertNotIn('src="/media/', html_r2)
            self.assertNotIn("<script>", html_r2)

    def test_6_image_urls_return_valid_http_and_absolute_og_tags(self):
        """6. Les URL des images retournent une réponse HTTP valide et des balises OG sans double domaine."""
        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post = Post.objects.create(
                    title="Article HTTP & OG",
                    slug="article-http-og",
                    excerpt="Extrait",
                    content_markdown="Contenu",
                    author=self.author,
                    status="published",
                    cover_image=self._make_png("og_test.png"),
                )
                img_resp = self.client.get(post.cover_image.url)
                try:
                    self.assertEqual(img_resp.status_code, 200)
                    self.assertEqual(b"".join(img_resp.streaming_content), TINY_PNG_BYTES)
                finally:
                    img_resp.close()

                # Private paths under /media/_private/ must stay blocked (404)
                private_file = Path(tmp_media) / "_private" / "secret.zip"
                private_file.parent.mkdir(parents=True, exist_ok=True)
                private_file.write_bytes(b"PK\x03\x04")
                self.assertEqual(self.client.get("/media/_private/secret.zip").status_code, 404)

                # Local relative URL builds clean absolute og:image
                detail_resp = self.client.get(post.get_absolute_url())
                self.assertEqual(detail_resp.status_code, 200)
                self.assertContains(detail_resp, f"http://testserver{post.cover_image.url}")

            # External CDN MEDIA_URL must NOT produce "http://testserverhttps://..."
            with override_settings(**_temp_storage_settings(tmp_media, media_url="https://media.mickaelcode.com/")):
                refreshed = Post.objects.get(pk=post.pk)
                request = self.factory.get(refreshed.get_absolute_url())
                og_url = refreshed.get_social_image_url(request)
                self.assertTrue(og_url.startswith("https://media.mickaelcode.com/blog/"))
                self.assertNotIn("testserverhttps://", og_url)

                detail_r2 = self.client.get(refreshed.get_absolute_url())
                self.assertContains(detail_r2, og_url)
                self.assertNotContains(detail_r2, "testserverhttps://")

    def test_7_missing_image_detected_by_model_admin_and_audit_command(self):
        """7. Une image absente est détectée et signalée correctement."""
        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post = Post.objects.create(
                    title="Article Image Cassée",
                    slug="article-image-cassee",
                    excerpt="Extrait",
                    content_markdown="Contenu",
                    author=self.author,
                    status="published",
                )
                # Point DB directly to a non-existent file (simulates ephemeral container wipe)
                Post.objects.filter(pk=post.pk).update(cover_image="blog/2026/12/disparue.jpg")
                post.refresh_from_db()

                self.assertFalse(post.cover_image_exists())

                post_admin = PostAdmin(Post, AdminSite())
                status_label = post_admin.cover_image_status(post)
                self.assertIn("FICHIER MANQUANT", status_label)
                self.assertIn("blog/2026/12/disparue.jpg", status_label)

                # Admin save_model warns without deleting the reference
                req = self.factory.post("/admin/blog/post/")
                req.user = self.author
                req.session = self.client.session
                req._messages = FallbackStorage(req)
                post_admin.save_model(req, post, form=None, change=True)
                warn_msgs = [str(m) for m in req._messages]
                self.assertTrue(any("introuvable" in m for m in warn_msgs))
                post.refresh_from_db()
                self.assertEqual(post.cover_image.name, "blog/2026/12/disparue.jpg")

                # CLI audit reports [MANQUANT]
                out = StringIO()
                call_command("audit_and_migrate_media", stdout=out)
                output = out.getvalue()
                self.assertIn("[MANQUANT]", output)
                self.assertIn("blog/2026/12/disparue.jpg", output)

    def test_8_r2_storage_configuration_and_idempotent_migration(self):
        """8. Le stockage persistant Cloudflare R2 et la migration idempotente fonctionnent après redéploiement."""
        # Verify CloudflareR2MediaStorage options and domain normalization
        self.assertEqual(normalize_public_domain("https://pub-abc123.r2.dev/"), "pub-abc123.r2.dev")
        self.assertEqual(normalize_public_domain("media.mickaelcode.com/"), "media.mickaelcode.com")

        r2_public = CloudflareR2MediaStorage(
            bucket_name="mickaelcode-media",
            access_key="dummy-key",
            secret_key="dummy-secret",
            endpoint_url="https://00acfa9a8a9b6b9a660ac7150df58918.r2.cloudflarestorage.com",
            custom_domain="media.mickaelcode.com",
        )
        self.assertEqual(r2_public.region_name, "auto")
        self.assertEqual(r2_public.addressing_style, "path")
        self.assertIsNone(r2_public.default_acl)
        self.assertFalse(r2_public.file_overwrite)
        self.assertFalse(r2_public.querystring_auth)
        self.assertEqual(
            r2_public.url("blog/2026/12/ecrancss.jpg"),
            "https://media.mickaelcode.com/blog/2026/12/ecrancss.jpg",
        )

        # Without custom_domain, querystring_auth MUST default to True (never emit unsigned private endpoint)
        r2_signed = CloudflareR2MediaStorage(
            bucket_name="mickaelcode-media",
            access_key="dummy-key",
            secret_key="dummy-secret",
            endpoint_url="https://00acfa9a8a9b6b9a660ac7150df58918.r2.cloudflarestorage.com",
        )
        self.assertTrue(r2_signed.querystring_auth)

        # Test idempotent migration from a local backup directory with --match-basename
        with TemporaryDirectory() as target_media, TemporaryDirectory() as source_backup:
            source_file = Path(source_backup) / "blog" / "2026" / "11" / "ecrancss.jpg"
            source_file.parent.mkdir(parents=True, exist_ok=True)
            source_file.write_bytes(TINY_PNG_BYTES)

            with override_settings(**_temp_storage_settings(target_media)):
                post = Post.objects.create(
                    title="Article À Récupérer",
                    slug="article-a-recuperer",
                    excerpt="Extrait",
                    content_markdown="Contenu",
                    author=self.author,
                    status="published",
                )
                Post.objects.filter(pk=post.pk).update(cover_image="blog/2026/12/ecrancss.jpg")
                post.refresh_from_db()
                self.assertFalse(post.cover_image_exists())

                # Dry-run does not create file
                dry_out = StringIO()
                call_command(
                    "audit_and_migrate_media",
                    migrate_from=source_backup,
                    match_basename=True,
                    dry_run=True,
                    stdout=dry_out,
                )
                self.assertIn("[DRY-RUN]", dry_out.getvalue())
                self.assertFalse(post.cover_image_exists())

                # Real migration uploads to exact DB path and preserves source file
                mig_out = StringIO()
                call_command(
                    "audit_and_migrate_media",
                    migrate_from=source_backup,
                    match_basename=True,
                    stdout=mig_out,
                )
                self.assertIn("[MIGRÉ]", mig_out.getvalue())
                self.assertTrue(post.cover_image_exists())
                self.assertTrue(source_file.is_file())

                # Second run is strictly idempotent (0 new uploads, no duplicates)
                second_out = StringIO()
                call_command(
                    "audit_and_migrate_media",
                    migrate_from=source_backup,
                    match_basename=True,
                    stdout=second_out,
                )
                self.assertIn("Présentes            : 1", second_out.getvalue())
                self.assertIn("Migrées              : 0", second_out.getvalue())

    def test_9_media_paths_strictly_separated_from_static_paths(self):
        """9. Les chemins des médias ne sont pas confondus avec les fichiers statiques."""
        self.assertNotEqual(settings.MEDIA_URL, settings.STATIC_URL)
        media_root = Path(settings.MEDIA_ROOT).resolve()
        static_root = Path(settings.STATIC_ROOT).resolve()
        self.assertNotEqual(media_root, static_root)
        self.assertNotIn(static_root, media_root.parents)
        self.assertNotIn(media_root, static_root.parents)
        for static_dir in settings.STATICFILES_DIRS:
            self.assertNotEqual(media_root, Path(static_dir).resolve())

        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post = Post.objects.create(
                    title="Article Séparation",
                    slug="article-separation",
                    excerpt="Extrait",
                    content_markdown="Contenu",
                    author=self.author,
                    status="published",
                    cover_image=self._make_png("media_only.png"),
                )
                self.assertTrue(post.cover_image.url.startswith("/media/"))
                self.assertFalse(post.cover_image.url.startswith("/static/"))

    def test_10_operations_never_delete_or_overwrite_referenced_media_files(self):
        """10. Aucune opération de nettoyage ou mise à jour ne supprime un fichier encore utilisé."""
        with TemporaryDirectory() as tmp_media:
            with override_settings(**_temp_storage_settings(tmp_media)):
                post1 = Post.objects.create(
                    title="Post 1",
                    slug="post-1",
                    excerpt="Extrait 1",
                    content_markdown="Contenu 1",
                    author=self.author,
                    status="published",
                    cover_image=self._make_png("same_name.png"),
                )
                post2 = Post.objects.create(
                    title="Post 2",
                    slug="post-2",
                    excerpt="Extrait 2",
                    content_markdown="Contenu 2",
                    author=self.author,
                    status="published",
                    cover_image=self._make_png("same_name.png"),
                )
                # Both posts keep distinct intact files (no silent clobbering)
                self.assertNotEqual(post1.cover_image.name, post2.cover_image.name)
                self.assertTrue(post1.cover_image_exists())
                self.assertTrue(post2.cover_image_exists())

                # Running audit never deletes referenced files
                call_command("audit_and_migrate_media", stdout=StringIO())
                self.assertTrue(post1.cover_image_exists())
                self.assertTrue(post2.cover_image_exists())
