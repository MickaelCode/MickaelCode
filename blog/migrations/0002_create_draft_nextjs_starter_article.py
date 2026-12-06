# Generated manually — idempotent, reversible creation of the Next.js starter kit article in DRAFT status.
# Never modifies or overwrites existing articles, and never auto-publishes.

import math
from django.db import migrations
from django.utils import timezone
from django.utils.text import slugify
from blog.management.commands.create_nextjs_starter_article import (
    ARTICLE_CATEGORY,
    ARTICLE_EXCERPT,
    ARTICLE_MARKDOWN,
    ARTICLE_META_DESCRIPTION,
    ARTICLE_META_TITLE,
    ARTICLE_SLUG,
    ARTICLE_TAGS,
    ARTICLE_TITLE,
)


def create_draft_article(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    Category = apps.get_model("blog", "Category")
    Tag = apps.get_model("blog", "Tag")
    User = apps.get_model("accounts", "User")

    if Post.objects.filter(slug=ARTICLE_SLUG).exists():
        return

    author = (
        User.objects.filter(username__iexact="MickaelCode").first()
        or User.objects.filter(is_superuser=True).order_by("id").first()
        or User.objects.filter(is_staff=True).order_by("id").first()
    )

    category_slug = slugify(ARTICLE_CATEGORY)
    category = Category.objects.filter(name=ARTICLE_CATEGORY).first() or Category.objects.filter(slug=category_slug).first()
    if category is None:
        category = Category.objects.create(
            name=ARTICLE_CATEGORY,
            slug=category_slug,
            description="Articles techniques, guides pratiques et architectures web modernes.",
        )

    words = len(ARTICLE_MARKDOWN.split())
    reading_time = max(1, math.ceil(words / 200))

    post = Post.objects.create(
        title=ARTICLE_TITLE,
        slug=ARTICLE_SLUG,
        excerpt=ARTICLE_EXCERPT,
        content_markdown=ARTICLE_MARKDOWN,
        author=author,
        category=category,
        status="draft",
        published_at=timezone.now(),
        reading_time_minutes=reading_time,
        meta_title=ARTICLE_META_TITLE,
        meta_description=ARTICLE_META_DESCRIPTION,
    )

    for tag_name in ARTICLE_TAGS:
        tag_slug = slugify(tag_name)
        tag = Tag.objects.filter(name=tag_name).first() or Tag.objects.filter(slug=tag_slug).first()
        if tag is None:
            tag = Tag.objects.create(name=tag_name, slug=tag_slug)
        post.tags.add(tag)


def remove_draft_article(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    # Never delete if the article has already been published or edited out of draft
    Post.objects.filter(slug=ARTICLE_SLUG, status="draft").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("blog", "0001_initial"),
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_draft_article, remove_draft_article),
    ]
