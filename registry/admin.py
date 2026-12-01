from django.contrib import admin

from .models import Agency, AgencyCitizenRecord, AgencyDatasetMapping, CanonicalSchema


@admin.register(Agency)
class AgencyAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "protocol", "health_status", "avg_latency_ms", "circuit_failures")
    list_filter = ("protocol", "health_status")
    search_fields = ("name", "code", "department")


@admin.register(CanonicalSchema)
class CanonicalSchemaAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "version")
    search_fields = ("name", "code")


@admin.register(AgencyDatasetMapping)
class AgencyDatasetMappingAdmin(admin.ModelAdmin):
    list_display = ("agency", "schema", "source_identifier_field", "is_active")
    list_filter = ("is_active", "agency", "schema")


@admin.register(AgencyCitizenRecord)
class AgencyCitizenRecordAdmin(admin.ModelAdmin):
    list_display = ("national_id", "agency", "schema", "updated_at")
    list_filter = ("agency", "schema")
    search_fields = ("national_id",)
