# Generated manually — idempotent, reversible seed for the Next.js starter kit resource entry in Admin.

from django.db import migrations


def create_starter_resource(apps, schema_editor):
    LeadMagnetResource = apps.get_model("marketing", "LeadMagnetResource")
    LeadMagnetResource.objects.get_or_create(
        slug="nextjs-studio-starter",
        defaults={
            "title": "Starter Kit Next.js — NOVA Studio",
            "download_filename": "nextjs-studio-starter.zip",
            "is_active": True,
        },
    )


def remove_starter_resource(apps, schema_editor):
    LeadMagnetResource = apps.get_model("marketing", "LeadMagnetResource")
    LeadMagnetResource.objects.filter(slug="nextjs-studio-starter", archive_file="").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("marketing", "0003_leadmagnetresource"),
    ]

    operations = [
        migrations.RunPython(create_starter_resource, remove_starter_resource),
    ]
