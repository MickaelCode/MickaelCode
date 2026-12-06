"""
Forms for the marketing application (Lead Magnet capture).
"""

import re
from django import forms
from .lead_magnets import LEAD_MAGNET_REGISTRY

SAFE_SOURCE_RE = re.compile(r"^[a-zA-Z0-9_.:-]{1,100}$")


class LeadMagnetCaptureForm(forms.Form):
    email = forms.EmailField(
        required=True,
        max_length=254,
        label="Adresse e-mail",
        error_messages={
            "required": "Veuillez renseigner votre adresse e-mail pour recevoir le Starter Kit.",
            "invalid": "Veuillez saisir une adresse e-mail valide (exemple : prenom@domaine.fr).",
            "max_length": "Cette adresse e-mail est trop longue.",
        },
        widget=forms.EmailInput(attrs={
            "autocomplete": "email",
            "inputmode": "email",
            "placeholder": "ton.email@exemple.fr",
            "required": True,
            "aria-required": "true",
            "class": (
                "w-full bg-[#121212] border border-neutral-700 focus:border-cyan "
                "focus:ring-2 focus:ring-cyan/40 focus:bg-[#181818] rounded-lg "
                "px-4 py-3 text-white text-sm placeholder-neutral-500 outline-none transition-all"
            ),
        }),
    )

    marketing_consent = forms.BooleanField(
        required=False,
        initial=False,
        label=(
            "J'accepte de recevoir par e-mail des conseils pratiques, des ressources "
            "pédagogiques et des informations sur les prochaines formations de MickaelCode "
            "(facultatif, désinscription en un clic)."
        ),
        widget=forms.CheckboxInput(attrs={
            "class": (
                "mt-0.5 h-4 w-4 rounded border-neutral-600 bg-[#121212] text-cyan "
                "focus:ring-2 focus:ring-cyan focus:ring-offset-0 cursor-pointer shrink-0"
            ),
        }),
    )

    lead_magnet = forms.CharField(
        required=False,
        max_length=100,
        initial="nextjs-studio-starter",
        widget=forms.HiddenInput(),
    )

    source = forms.CharField(
        required=False,
        max_length=100,
        initial="blog_template_nextjs",
        widget=forms.HiddenInput(),
    )

    # Anti-bot honeypot field (kept invisible to humans, rejected if populated)
    website_url = forms.CharField(
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={
            "tabindex": "-1",
            "autocomplete": "off",
            "aria-hidden": "true",
        }),
    )

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if "\r" in email or "\n" in email:
            raise forms.ValidationError("Adresse e-mail invalide.")
        return email

    def clean_lead_magnet(self):
        slug = (self.cleaned_data.get("lead_magnet") or "nextjs-studio-starter").strip()
        if slug not in LEAD_MAGNET_REGISTRY:
            raise forms.ValidationError("Ressource demandée non reconnue.")
        return slug

    def clean_source(self):
        source = (self.cleaned_data.get("source") or "blog_template_nextjs").strip()
        if not SAFE_SOURCE_RE.match(source):
            return "blog_template_nextjs"
        return source

    def clean_website_url(self):
        bot_value = self.cleaned_data.get("website_url", "")
        if bot_value:
            raise forms.ValidationError("Requête rejetée par la protection anti-spam.")
        return bot_value
