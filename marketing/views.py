import logging
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit
from .forms import LeadMagnetCaptureForm, SAFE_SOURCE_RE
from .lead_magnets import (
    generate_r2_signed_download_url,
    get_lead_magnet_config,
    is_archive_available,
    is_r2_lead_magnet_enabled,
    is_safe_token_format,
    resolve_local_archive_path,
    send_lead_magnet_email,
)
from .models import (
    LeadMagnetDownloadToken,
    LeadMagnetEvent,
    LeadMagnetLead,
    NewsletterSubscriber,
)
from .services import get_newsletter_service

logger = logging.getLogger(__name__)


def _get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _is_ajax(request) -> bool:
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
    )


def _apply_private_headers(response):
    response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_POST
def subscribe_view(request):
    """
    Voluntary GDPR-compliant newsletter subscription.
    """
    email = request.POST.get("email", "").strip().lower()
    consent = request.POST.get("consent") == "on" or request.POST.get("consent") is True

    if not email:
        messages.error(request, "Veuillez renseigner une adresse email valide.")
        return redirect(request.META.get("HTTP_REFERER", "core:home"))

    if not consent:
        messages.error(request, "Veuillez accepter les conditions de réception de la newsletter.")
        return redirect(request.META.get("HTTP_REFERER", "core:home"))

    ip_addr = _get_client_ip(request)

    subscriber, created = NewsletterSubscriber.objects.get_or_create(
        email=email,
        defaults={
            "consent_given": True,
            "consent_timestamp": timezone.now(),
            "consent_ip": ip_addr,
            "source": request.POST.get("source", "website_form"),
            "status": "subscribed"
        }
    )

    if not created:
        # Existing subscriber re-subscribing with fresh consent
        subscriber.status = "subscribed"
        subscriber.consent_given = True
        subscriber.consent_timestamp = timezone.now()
        subscriber.consent_ip = ip_addr
        subscriber.save()

    # Sync with Brevo
    service = get_newsletter_service()
    service.sync_contact(subscriber)

    messages.success(request, "Merci ! Vous êtes bien inscrit à la newsletter technique de MickaelCode.")
    return redirect(request.META.get("HTTP_REFERER", "core:home"))


def unsubscribe_token_view(request, token):
    """
    1-click instant unsubscribe from newsletter using unique secret token.
    Also records marketing opt-out timestamp on any matching LeadMagnetLead rows.
    """
    subscriber = get_object_or_404(NewsletterSubscriber, unsubscribe_token=token)
    subscriber.unsubscribe()
    LeadMagnetLead.objects.filter(email=subscriber.email, marketing_consent=True).update(
        marketing_consent=False,
        unsubscribed_at=timezone.now(),
    )

    # Sync unsubscribe to provider
    service = get_newsletter_service()
    service.unsubscribe_contact(subscriber.email)

    return render(request, "marketing/unsubscribed.html", {"subscriber": subscriber})


def unsubscribe_view(request):
    """
    Manual unsubscribe form allowing user to input their email.
    """
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        subscriber = NewsletterSubscriber.objects.filter(email=email).first()
        if subscriber:
            subscriber.unsubscribe()
            service = get_newsletter_service()
            service.unsubscribe_contact(email)
        if email:
            LeadMagnetLead.objects.filter(email=email, marketing_consent=True).update(
                marketing_consent=False,
                unsubscribed_at=timezone.now(),
            )
        messages.success(request, f"L'adresse {email} a bien été désinscrite de nos listes de diffusion.")
        return render(request, "marketing/unsubscribed.html", {"email": email})

    return render(request, "marketing/unsubscribe_form.html")


@require_GET
def starter_kit_nextjs_view(request):
    """
    Dedicated landing page for the Next.js Studio Starter Kit lead magnet (/starter-kit-nextjs/).
    """
    slug = "nextjs-studio-starter"
    cfg = get_lead_magnet_config(slug)
    form = LeadMagnetCaptureForm(initial={
        "lead_magnet": slug,
        "source": "landing_starter_kit_nextjs",
    })
    return render(request, "marketing/starter_kit_nextjs.html", {
        "form": form,
        "lead_magnet_cfg": cfg,
        "lead_magnet_slug": slug,
        "lead_magnet_source": "landing_starter_kit_nextjs",
        "archive_available": is_archive_available(slug),
    })


@require_POST
@ratelimit(key="ip", rate="10/h", method=["POST"], block=False)
def lead_magnet_request_view(request):
    """
    Handles lead magnet email capture with GDPR consent separation, duplicate protection,
    rate-limiting, honeypot protection, hashed temporary download tokens, and optional email delivery.
    Supports both AJAX/JSON and standard progressive HTML POST.
    """
    is_ajax = _is_ajax(request)

    if getattr(request, "limited", False):
        error_msg = "Trop de demandes ont été effectuées récemment. Veuillez patienter avant de réessayer."
        if is_ajax:
            return JsonResponse({"ok": False, "error": error_msg}, status=429)
        messages.error(request, error_msg)
        return render(request, "marketing/starter_kit_nextjs.html", {
            "form": LeadMagnetCaptureForm(),
            "lead_magnet_cfg": get_lead_magnet_config("nextjs-studio-starter"),
            "lead_magnet_slug": "nextjs-studio-starter",
            "lead_magnet_source": "landing_starter_kit_nextjs",
            "archive_available": is_archive_available("nextjs-studio-starter"),
        }, status=429)

    form = LeadMagnetCaptureForm(request.POST)
    if not form.is_valid():
        # Flatten first user-friendly validation message
        first_error = "Veuillez vérifier les informations saisies."
        for field_errors in form.errors.values():
            if field_errors:
                first_error = str(field_errors[0])
                break

        if is_ajax:
            return JsonResponse({
                "ok": False,
                "error": first_error,
                "errors": {k: [str(e) for e in v] for k, v in form.errors.items()},
            }, status=400)

        return render(request, "marketing/starter_kit_nextjs.html", {
            "form": form,
            "lead_magnet_cfg": get_lead_magnet_config("nextjs-studio-starter"),
            "lead_magnet_slug": "nextjs-studio-starter",
            "lead_magnet_source": form.data.get("source", "landing_starter_kit_nextjs"),
            "archive_available": is_archive_available("nextjs-studio-starter"),
        }, status=400)

    email = form.cleaned_data["email"]
    lead_magnet_slug = form.cleaned_data["lead_magnet"]
    source = form.cleaned_data["source"]
    marketing_consent = bool(form.cleaned_data.get("marketing_consent", False))
    cfg = get_lead_magnet_config(lead_magnet_slug)
    ip_addr = _get_client_ip(request)
    now = timezone.now()

    try:
        with transaction.atomic():
            lead, created = LeadMagnetLead.objects.get_or_create(
                email=email,
                lead_magnet=lead_magnet_slug,
                defaults={
                    "source": source,
                    "request_count": 1,
                    "last_requested_at": now,
                    "marketing_consent": marketing_consent,
                    "marketing_consent_at": now if marketing_consent else None,
                    "marketing_consent_ip": ip_addr if marketing_consent else None,
                    "marketing_consent_text": cfg["consent_text"] if marketing_consent else "",
                },
            )
            if not created:
                lead.record_request()
                if marketing_consent and not lead.marketing_consent:
                    # Upgrade consent only when explicitly granted; NEVER downgrade True -> False
                    lead.marketing_consent = True
                    lead.marketing_consent_at = now
                    lead.marketing_consent_ip = ip_addr
                    lead.marketing_consent_text = cfg["consent_text"]
                    lead.unsubscribed_at = None
                    lead.save(update_fields=[
                        "marketing_consent",
                        "marketing_consent_at",
                        "marketing_consent_ip",
                        "marketing_consent_text",
                        "unsubscribed_at",
                        "updated_at",
                    ])

            ttl_hours = getattr(settings, "LEAD_MAGNET_TOKEN_TTL_HOURS", 24)
            max_uses = getattr(settings, "LEAD_MAGNET_TOKEN_MAX_USES", 3)
            raw_token, _ = LeadMagnetDownloadToken.create_for_lead(
                lead=lead,
                ttl_hours=ttl_hours,
                max_uses=max_uses,
            )

            # Privacy-first conversion event (ZERO PII stored)
            LeadMagnetEvent.objects.create(
                lead_magnet=lead_magnet_slug,
                source=source,
                event_type=LeadMagnetEvent.EVENT_FORM_SUBMITTED,
            )
    except Exception as exc:
        # Never leak technical details or prospect email
        logger.error("Failed to persist lead magnet request (%s)", exc.__class__.__name__)
        generic_err = "Une erreur momentanée est survenue. Veuillez réessayer dans quelques instants."
        if is_ajax:
            return JsonResponse({"ok": False, "error": generic_err}, status=500)
        messages.error(request, generic_err)
        return redirect("starter_kit_nextjs")

    # Sync optional marketing opt-in ONLY when explicitly consented
    if marketing_consent:
        try:
            subscriber, sub_created = NewsletterSubscriber.objects.get_or_create(
                email=email,
                defaults={
                    "status": "subscribed",
                    "consent_given": True,
                    "consent_timestamp": now,
                    "consent_ip": ip_addr,
                    "source": f"lead_magnet:{lead_magnet_slug}",
                },
            )
            if not sub_created and subscriber.status != "subscribed":
                subscriber.status = "subscribed"
                subscriber.consent_given = True
                subscriber.consent_timestamp = now
                subscriber.consent_ip = ip_addr
                subscriber.save(update_fields=[
                    "status", "consent_given", "consent_timestamp", "consent_ip", "updated_at"
                ])
            service = get_newsletter_service()
            service.sync_contact(subscriber)
        except Exception as exc:
            logger.warning("Optional newsletter sync failed for lead_id=%s (%s)", lead.pk, exc.__class__.__name__)

    # Verify archive availability BEFORE claiming download success
    archive_available = is_archive_available(lead_magnet_slug)
    download_url = reverse("marketing:lead_magnet_download", kwargs={"token": raw_token})

    if not archive_available:
        unavailable_msg = (
            "Ta demande a bien été enregistrée, mais le lien de téléchargement du template est "
            "momentanément indisponible. Réessaie dans quelques instants ou contacte-moi via la page Contact."
        )
        if is_ajax:
            return _apply_private_headers(JsonResponse({
                "ok": False,
                "error": unavailable_msg,
                "archive_available": False,
                "download_url": download_url,
            }, status=503))

        response = render(request, "marketing/lead_magnet_error.html", {
            "error_title": "Téléchargement momentanément indisponible",
            "error_message": unavailable_msg,
        }, status=503)
        return _apply_private_headers(response)

    # Attempt transactional confirmation email without ever blocking direct download
    email_sent = send_lead_magnet_email(lead, raw_token, request=request)

    if email_sent:
        confirmation_msg = (
            "Ton accès est prêt ! Cliquez sur le bouton ci-dessous pour télécharger le template "
            "(un lien temporaire t'a également été envoyé par e-mail)."
        )
    else:
        confirmation_msg = (
            "Ton accès est prêt ! Tu peux télécharger le template directement ci-dessous "
            "(l'envoi de la copie par e-mail est temporairement indisponible)."
        )

    if is_ajax:
        return _apply_private_headers(JsonResponse({
            "ok": True,
            "download_url": download_url,
            "filename": cfg["filename"],
            "email_sent": email_sent,
            "archive_available": archive_available,
            "already_registered": not created,
            "message": confirmation_msg,
        }, status=200))

    # Store opaque token in session (zero PII in URL) and redirect (PRG pattern)
    request.session["lead_magnet_confirmation"] = {
        "token": raw_token,
        "slug": lead_magnet_slug,
        "email_sent": email_sent,
        "already_registered": not created,
    }
    return redirect("marketing:lead_magnet_confirmation")


@require_GET
def lead_magnet_confirmation_view(request):
    """
    Post-capture confirmation page (noindex, no PII in URL or HTML).
    """
    payload = request.session.get("lead_magnet_confirmation")
    if not payload or not is_safe_token_format(payload.get("token", "")):
        return redirect("starter_kit_nextjs")

    slug = payload.get("slug", "nextjs-studio-starter")
    cfg = get_lead_magnet_config(slug)
    if not cfg:
        return redirect("starter_kit_nextjs")

    download_url = reverse("marketing:lead_magnet_download", kwargs={"token": payload["token"]})
    response = render(request, "marketing/lead_magnet_confirmation.html", {
        "lead_magnet_cfg": cfg,
        "download_url": download_url,
        "email_sent": bool(payload.get("email_sent", False)),
        "already_registered": bool(payload.get("already_registered", False)),
        "archive_available": is_archive_available(slug),
    })
    return _apply_private_headers(response)


@require_GET
@ratelimit(key="ip", rate="30/h", method=["GET"], block=False)
def lead_magnet_download_view(request, token):
    """
    Secure private file delivery endpoint.
    Resolves the authorized ZIP strictly from server-side registry via a hashed temporary token.
    Clients can NEVER specify a file path.
    """
    if getattr(request, "limited", False):
        response = render(request, "marketing/lead_magnet_error.html", {
            "error_title": "Trop de téléchargements",
            "error_message": "Vous avez effectué trop de tentatives de téléchargement. Veuillez patienter avant de réessayer.",
        }, status=429)
        return _apply_private_headers(response)

    if not is_safe_token_format(token):
        raise Http404("Jeton de téléchargement invalide.")

    token_hash = LeadMagnetDownloadToken.hash_token(token)
    token_obj = LeadMagnetDownloadToken.objects.select_related("lead").filter(token_hash=token_hash).first()
    if token_obj is None:
        raise Http404("Lien de téléchargement introuvable.")

    if not token_obj.is_valid:
        response = render(request, "marketing/lead_magnet_error.html", {
            "error_title": "Lien expiré ou limite atteinte",
            "error_message": (
                "Ce lien de téléchargement temporaire a expiré ou a atteint sa limite d'utilisations. "
                "Vous pouvez demander un nouveau lien gratuitement en saisissant votre adresse e-mail."
            ),
        }, status=410)
        return _apply_private_headers(response)

    cfg = get_lead_magnet_config(token_obj.lead.lead_magnet)
    if not cfg:
        raise Http404("Ressource non autorisée.")

    # R2 private bucket signed URL mode
    if is_r2_lead_magnet_enabled():
        signed_url = generate_r2_signed_download_url(cfg["slug"])
        if not signed_url:
            response = render(request, "marketing/lead_magnet_error.html", {
                "error_title": "Archive temporairement indisponible",
                "error_message": (
                    "L'archive du Starter Kit est actuellement en cours de préparation sur notre espace privé. "
                    "Veuillez réessayer ultérieurement."
                ),
            }, status=503)
            return _apply_private_headers(response)

        if not token_obj.consume():
            response = render(request, "marketing/lead_magnet_error.html", {
                "error_title": "Lien expiré ou limite atteinte",
                "error_message": "Ce lien de téléchargement temporaire n'est plus valide. Veuillez en demander un nouveau.",
            }, status=410)
            return _apply_private_headers(response)

        token_obj.lead.record_download()
        LeadMagnetEvent.objects.create(
            lead_magnet=cfg["slug"],
            source=token_obj.lead.source,
            event_type=LeadMagnetEvent.EVENT_DOWNLOAD_SERVED,
        )
        return _apply_private_headers(HttpResponseRedirect(signed_url))

    # Local private storage mode (outside static/ and public media/)
    archive_path = resolve_local_archive_path(cfg["slug"])
    if archive_path is None:
        response = render(request, "marketing/lead_magnet_error.html", {
            "error_title": "Archive en cours de préparation",
            "error_message": (
                "L'archive du Starter Kit n'est pas encore disponible au téléchargement. "
                "Elle sera accessible dès sa vérification finale."
            ),
        }, status=503)
        return _apply_private_headers(response)

    if not token_obj.consume():
        response = render(request, "marketing/lead_magnet_error.html", {
            "error_title": "Lien expiré ou limite atteinte",
            "error_message": "Ce lien de téléchargement temporaire n'est plus valide. Veuillez en demander un nouveau.",
        }, status=410)
        return _apply_private_headers(response)

    token_obj.lead.record_download()
    LeadMagnetEvent.objects.create(
        lead_magnet=cfg["slug"],
        source=token_obj.lead.source,
        event_type=LeadMagnetEvent.EVENT_DOWNLOAD_SERVED,
    )
    file_handle = open(archive_path, "rb")
    response = FileResponse(
        file_handle,
        as_attachment=True,
        filename=cfg["filename"],
        content_type=cfg["content_type"],
    )
    return _apply_private_headers(response)


@require_POST
@ratelimit(key="ip", rate="60/m", method=["POST"], block=False)
def lead_magnet_event_view(request):
    """
    Lightweight privacy-first conversion beacon (block_viewed / cta_clicked).
    Accepts ONLY non-PII event metadata; never stores email, IP, or presigned URLs.
    """
    if getattr(request, "limited", False):
        return _apply_private_headers(HttpResponse(status=429))

    event_type = (request.POST.get("event_type") or "").strip()
    if event_type not in (LeadMagnetEvent.EVENT_BLOCK_VIEWED, LeadMagnetEvent.EVENT_CTA_CLICKED):
        return _apply_private_headers(HttpResponse(status=400))

    lead_magnet = (request.POST.get("lead_magnet") or "nextjs-studio-starter").strip()
    if not get_lead_magnet_config(lead_magnet):
        return _apply_private_headers(HttpResponse(status=400))

    raw_source = (request.POST.get("source") or "blog_template_nextjs").strip()
    source = raw_source if SAFE_SOURCE_RE.match(raw_source) else "blog_template_nextjs"

    LeadMagnetEvent.objects.create(
        lead_magnet=lead_magnet,
        source=source,
        event_type=event_type,
    )
    return _apply_private_headers(HttpResponse(status=204))

