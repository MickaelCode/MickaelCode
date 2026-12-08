from django.urls import path
from . import views

app_name = "marketing"

urlpatterns = [
    path("subscribe/", views.subscribe_view, name="subscribe"),
    path("unsubscribe/", views.unsubscribe_view, name="unsubscribe_view"),
    path("unsubscribe/<uuid:token>/", views.unsubscribe_token_view, name="unsubscribe_token"),
    path("lead-magnet/request/", views.lead_magnet_request_view, name="lead_magnet_request"),
    path("lead-magnet/confirmation/", views.lead_magnet_confirmation_view, name="lead_magnet_confirmation"),
    path("lead-magnet/download/<str:token>/", views.lead_magnet_download_view, name="lead_magnet_download"),
    path("lead-magnet/event/", views.lead_magnet_event_view, name="lead_magnet_event"),
]
