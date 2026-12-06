"""
Management command to create the Next.js free starter kit blog article in DRAFT status.
Safe and idempotent: never auto-publishes and never overwrites an existing article.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from blog.models import Category, Post, Tag

ARTICLE_SLUG = "template-nextjs-gratuit"
ARTICLE_TITLE = "Crée ton premier site professionnel avec l’IA : template Next.js gratuit"
ARTICLE_EXCERPT = (
    "Télécharge gratuitement un template Next.js personnalisable et découvre comment "
    "utiliser l’IA pour créer ton site web, modifier le code et préparer sa mise en ligne."
)
ARTICLE_META_TITLE = "Template Next.js gratuit : crée un site web avec l’IA"
ARTICLE_META_DESCRIPTION = (
    "Télécharge gratuitement un template Next.js personnalisable et découvre comment "
    "utiliser l’IA pour créer ton site web, modifier le code et préparer sa mise en ligne."
)
ARTICLE_CATEGORY = "Développement web"
ARTICLE_TAGS = [
    "Next.js",
    "Intelligence artificielle",
    "Développement web",
    "JavaScript",
    "React",
    "Starter Kit",
    "Création de site web",
]

ARTICLE_MARKDOWN = """Tu souhaites créer ton propre site web, mais tu ne sais pas par où commencer ? Tu utilises déjà ChatGPT ou un autre assistant d’intelligence artificielle pour générer du code, mais tu ne sais pas toujours comment transformer ce code en un véritable site fonctionnel ?

Tu n’as pas forcément besoin de partir d’une page blanche.

Je te propose de télécharger gratuitement un template de site web construit avec **Next.js**, que tu pourras personnaliser avec l’aide de l’intelligence artificielle.

L’objectif : te donner une base concrète pour apprendre à créer un site professionnel, comprendre son fonctionnement et progresser vers davantage d’autonomie technique.

## 1. Télécharge gratuitement le template Next.js

Le starter kit te permet de partir d’un projet existant plutôt que de devoir construire immédiatement toute l’architecture de ton site.

Il est conçu pour servir de base à un portfolio, un site de présentation ou un site vitrine, selon les fonctionnalités effectivement présentes dans le projet fourni.

Tu pourras notamment travailler sur :

- La personnalisation des textes et des couleurs.
- La modification des sections et de la mise en page.
- L’intégration de tes propres images et de ton identité visuelle.
- La compréhension de la structure d’un projet Next.js.
- L’utilisation de l’IA pour modifier et améliorer ton code.

**Le téléchargement contient le projet source**, afin que tu puisses l’examiner et le modifier sur ton propre ordinateur.

### Télécharger le Starter Kit

Pour recevoir le dossier `nextjs-studio-starter`, renseigne ton adresse email dans le formulaire ci-dessous.

[EMPLACEMENT DU FORMULAIRE DE TÉLÉCHARGEMENT]

Le téléchargement est gratuit. Ton adresse email sert à te transmettre le lien et, uniquement si tu y consens séparément, à recevoir des conseils et des ressources pédagogiques sur le développement web avec l’IA.

## 2. Personnalise ton site avec l’intelligence artificielle

Une fois le projet récupéré, tu peux utiliser un assistant de programmation comme ChatGPT ou un outil de développement assisté par IA pour adapter le template à tes besoins.

Commence par des modifications simples : le titre principal, les couleurs, les textes de présentation et les sections visibles sur la page d’accueil.

Tu peux par exemple utiliser ce prompt :

```text
Analyse la structure de ce projet Next.js avant de modifier le code.

Je souhaite personnaliser ce site pour mon activité.

Commence par identifier :
- les fichiers qui contrôlent les pages ;
- les composants réutilisables ;
- les fichiers de configuration ;
- les endroits où modifier les textes, couleurs et images.

Propose ensuite un plan de modification.
Ne change pas l'architecture et ne supprime aucune fonctionnalité
sans expliquer pourquoi.

Après validation, effectue les modifications et vérifie
que le projet fonctionne toujours.
```

Cette méthode est plus fiable que de demander à l’IA de réécrire tout le projet en une seule fois.

L’objectif n’est pas seulement d’obtenir un résultat visuellement convaincant : c’est aussi de comprendre les changements effectués et de pouvoir les maintenir.

## 3. Comprends les limites du code généré par l’IA

L’intelligence artificielle peut accélérer considérablement le développement web. Elle peut aussi introduire des erreurs, modifier involontairement des composants ou produire un code qui semble correct sans fonctionner dans tous les cas.

Un site qui s’affiche sur ton ordinateur n’est pas nécessairement prêt à être publié.

Avant de mettre ton projet en ligne, il faut notamment vérifier :

- Que les dépendances sont correctement installées.
- Que le projet compile sans erreur.
- Que les liens et les formulaires fonctionnent.
- Que les clés et variables d’environnement sont configurées correctement.
- Que les données sensibles ne sont pas exposées.
- Que le site fonctionne sur mobile et sur ordinateur.
- Que le déploiement et le nom de domaine sont correctement configurés.

Ces étapes demandent des connaissances différentes de celles nécessaires pour modifier quelques textes ou générer une interface.

## 4. Passe du template à un véritable site en production

Personnaliser un template constitue une première étape. Mettre en ligne un site fiable en est une autre.

Il faut comprendre comment fonctionne le projet, diagnostiquer les erreurs, configurer l’hébergement et vérifier que les fonctionnalités marchent une fois le site publié.

Si tu souhaites aller plus loin, une formation dédiée — **« Créer et mettre en ligne son site professionnel avec l’IA et Next.js »** — est actuellement en préparation pour suivre une méthode structurée afin de créer, modifier, corriger et déployer tes propres projets web avec l’aide de l’IA.

**La véritable autonomie ne consiste pas à laisser l’IA écrire tout le code. Elle consiste à savoir quoi lui demander, à vérifier ce qu’elle produit et à résoudre les problèmes lorsqu’ils apparaissent.**

## 5. À toi de jouer

Télécharge le Starter Kit, explore sa structure et commence par personnaliser une première section.

Avance progressivement, teste chaque modification et conserve une version fonctionnelle de ton projet avant d’entreprendre des changements importants.

Tu disposeras ainsi d’une base concrète pour apprendre à développer avec Next.js et l’intelligence artificielle.

**[Télécharger gratuitement le Starter Kit Next.js](#starter-kit-form)**
"""


class Command(BaseCommand):
    help = "Crée l'article de blog 'template-nextjs-gratuit' en statut brouillon (draft) sans écraser d'article existant."

    def handle(self, *args, **options):
        User = get_user_model()
        author = (
            User.objects.filter(username__iexact="MickaelCode").first()
            or User.objects.filter(is_superuser=True).order_by("id").first()
            or User.objects.filter(is_staff=True).order_by("id").first()
        )

        category, _ = Category.objects.get_or_create(
            name=ARTICLE_CATEGORY,
            defaults={"description": "Articles techniques, guides pratiques et architectures web modernes."},
        )

        post, created = Post.objects.get_or_create(
            slug=ARTICLE_SLUG,
            defaults={
                "title": ARTICLE_TITLE,
                "excerpt": ARTICLE_EXCERPT,
                "content_markdown": ARTICLE_MARKDOWN,
                "author": author,
                "category": category,
                "status": "draft",
                "meta_title": ARTICLE_META_TITLE,
                "meta_description": ARTICLE_META_DESCRIPTION,
            },
        )

        if created:
            for tag_name in ARTICLE_TAGS:
                tag, _ = Tag.objects.get_or_create(name=tag_name)
                post.tags.add(tag)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Article créé en brouillon (draft) : '{post.title}' (slug='{post.slug}', id={post.pk})."
                )
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    f"L'article '{post.slug}' existe déjà (statut='{post.status}', id={post.pk}) — aucune modification appliquée."
                )
            )
