from django.urls import path

from . import views

urlpatterns = [
    path("consents/grant/", views.grant_consent, name="grant_consent"),
    path("consents/<uuid:consent_id>/revoke/", views.revoke_consent, name="revoke_consent"),
]
