import json

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from exchange.bus import execute_interoperable_fetch, verify_audit_chain
from exchange.models import CitizenProfile, DataExchangeLog

from .models import Agency, AgencyDatasetMapping, CanonicalSchema


def interop_console(request):
    """
    Consolidated Interoperability Console combining:
    - Live XML/SOAP/JSON Adapter Lab
    - Registered Agencies & Circuit Breakers + Canonical Schemas
    - Tamper-Evident SHA-256 Audit Ledger
    - Interactive REST API v1 Tester
    """
    active_tab = request.GET.get("tab", "lab")
    if active_tab not in ("lab", "agencies", "audit", "api"):
        active_tab = "lab"

    agencies = Agency.objects.prefetch_related("dataset_mappings__schema").all()
    schemas = CanonicalSchema.objects.all()
    mappings = AgencyDatasetMapping.objects.select_related("agency", "schema").all()
    citizens = CitizenProfile.objects.filter(role=CitizenProfile.Role.CITIZEN)

    lab_result = None
    selected_citizen_nid = request.GET.get("national_id") or (
        citizens.first().national_id if citizens.exists() else ""
    )
    selected_agency_code = request.GET.get("agency_code") or (
        agencies.first().code if agencies.exists() else ""
    )
    selected_schema_code = request.GET.get("schema_code") or (
        schemas.first().code if schemas.exists() else ""
    )
    require_consent = True

    if request.method == "POST" and request.POST.get("action") == "run_lab":
        active_tab = "lab"
        selected_citizen_nid = request.POST.get("national_id", "").strip()
        selected_agency_code = request.POST.get("agency_code", "").strip()
        selected_schema_code = request.POST.get("schema_code", "").strip()
        require_consent = request.POST.get("require_consent") == "1"

        citizen = CitizenProfile.objects.filter(national_id=selected_citizen_nid).first()
        agency = Agency.objects.filter(code=selected_agency_code).first()
        schema = CanonicalSchema.objects.filter(code=selected_schema_code).first()

        if citizen and agency and schema:
            outcome = execute_interoperable_fetch(
                citizen=citizen,
                provider_agency=agency,
                schema=schema,
                purpose="Live Interoperability Lab Query",
                correlation_id=getattr(request, "correlation_id", None),
                requesting_service="GovBridge Interoperability Lab",
                require_consent=require_consent,
            )
            mapping = AgencyDatasetMapping.objects.filter(
                agency=agency, schema=schema
            ).first()
            lab_result = {
                "outcome": outcome,
                "canonical_pretty": json.dumps(outcome.canonical_payload or {}, indent=2),
                "mapping_pretty": json.dumps(mapping.field_mappings, indent=2)
                if mapping
                else "{}",
            }
        else:
            messages.error(request, "Please choose a valid Citizen, Agency, and Schema.")

    status_filter = request.GET.get("status", "").strip()
    agency_filter = request.GET.get("agency", "").strip()
    logs = DataExchangeLog.objects.select_related(
        "citizen", "provider_agency", "schema", "consent"
    )
    if status_filter:
        logs = logs.filter(status=status_filter)
    if agency_filter:
        logs = logs.filter(provider_agency__code=agency_filter)

    return render(
        request,
        "registry/console.html",
        {
            "active_tab": active_tab,
            "agencies": agencies,
            "schemas": schemas,
            "mappings": mappings,
            "citizens": citizens,
            "lab_result": lab_result,
            "selected_citizen_nid": selected_citizen_nid,
            "selected_agency_code": selected_agency_code,
            "selected_schema_code": selected_schema_code,
            "require_consent": require_consent,
            "logs": logs[:50],
            "verification": verify_audit_chain(),
            "status_choices": DataExchangeLog.Status.choices,
            "status_filter": status_filter,
            "agency_filter": agency_filter,
        },
    )


@require_POST
def toggle_agency_health(request, code):
    """Simulate agency degradation/outage or recovery to test circuit breakers."""
    agency = get_object_or_404(Agency, code=code)
    new_status = request.POST.get("health_status")
    if new_status in Agency.HealthStatus.values:
        agency.health_status = new_status
        if new_status == Agency.HealthStatus.HEALTHY:
            agency.circuit_failures = 0
            agency.circuit_open_until = None
        agency.save(update_fields=["health_status", "circuit_failures", "circuit_open_until"])
        messages.info(
            request,
            f"Agency '{agency.name}' status set to {agency.get_health_status_display()}.",
        )
    return redirect(f"{reverse('interop_console')}?tab=agencies")
