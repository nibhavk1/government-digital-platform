from django.contrib import admin

from .models import GovernmentService, ServiceApplication, VerificationStep


class VerificationStepInline(admin.TabularInline):
    model = VerificationStep
    extra = 0
    readonly_fields = ("order", "step_title", "agency", "schema", "status", "exchange_log")


@admin.register(GovernmentService)
class GovernmentServiceAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "category", "lead_agency", "sla_hours", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("name", "code")


@admin.register(ServiceApplication)
class ServiceApplicationAdmin(admin.ModelAdmin):
    list_display = ("reference_number", "citizen", "service", "status", "created_at")
    list_filter = ("status", "service")
    search_fields = ("reference_number", "citizen__national_id")
    inlines = [VerificationStepInline]
