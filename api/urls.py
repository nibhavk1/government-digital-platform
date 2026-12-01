from django.urls import path

from . import views

urlpatterns = [
    path("v1/health/", views.health_endpoint, name="api_health"),
    path("v1/agencies/", views.agencies_endpoint, name="api_agencies"),
    path("v1/exchange/query/", views.exchange_query_endpoint, name="api_exchange_query"),
    path("v1/audit/verify/", views.audit_verify_endpoint, name="api_audit_verify"),
    path(
        "v1/citizens/<str:national_id>/wallet/",
        views.citizen_wallet_endpoint,
        name="api_citizen_wallet",
    ),
    path("v1/openapi.json", views.openapi_spec, name="api_openapi"),
]
