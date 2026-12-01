from django.contrib import admin

from .models import CitizenProfile, ConsentGrant, DataExchangeLog


@admin.register(CitizenProfile)
class CitizenProfileAdmin(admin.ModelAdmin):
    list_display = ("full_name", "national_id", "role", "agency", "email")
    list_filter = ("role", "agency")
    search_fields = ("full_name", "national_id", "email")


@admin.register(ConsentGrant)
class ConsentGrantAdmin(admin.ModelAdmin):
    list_display = ("citizen", "provider_agency", "schema", "status", "granted_at", "expires_at")
    list_filter = ("status", "provider_agency", "schema")
    search_fields = ("citizen__national_id", "purpose")


@admin.register(DataExchangeLog)
class DataExchangeLogAdmin(admin.ModelAdmin):
    list_display = (
        "sequence_number",
        "correlation_id",
        "provider_agency",
        "schema",
        "status",
        "latency_ms",
        "created_at",
    )
    list_filter = ("status", "protocol_used", "provider_agency")
    search_fields = ("correlation_id", "citizen__national_id", "record_hash")
    readonly_fields = ("prev_hash", "record_hash", "hmac_signature")
