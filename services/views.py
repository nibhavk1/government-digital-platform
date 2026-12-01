import json

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from exchange.bus import execute_interoperable_fetch, verify_audit_chain
from exchange.models import CitizenProfile, ConsentGrant, DataExchangeLog
from registry.models import Agency, AgencyDatasetMapping, CanonicalSchema

from .models import GovernmentService, ServiceApplication
from .orchestrator import (
    create_service_application,
    grant_bundle_consents,
    orchestrate_application,
)


def _get_profile(user):
    if not user.is_authenticated:
        return None
    return getattr(user, "citizen_profile", None)


_FIELD_LABELS = {
    "national_id": "National ID",
    "full_name": "Full Legal Name",
    "date_of_birth": "Date of Birth",
    "citizenship_status": "Citizenship Status",
    "residency_city": "City",
    "taxpayer_tin": "Taxpayer ID (TIN)",
    "compliance_status": "Tax Standing",
    "filing_year": "Assessment Year",
    "outstanding_balance": "Outstanding Balance",
    "insurance_id": "Health Insurance ID",
    "plan_tier": "Coverage Tier",
    "eligibility_status": "Eligibility",
    "primary_clinic": "Assigned Clinic",
    "license_number": "License Number",
    "license_class": "License Class",
    "license_status": "License Standing",
    "expiry_date": "Valid Until",
    "parcel_id": "Property Parcel ID",
    "registered_address": "Registered Address",
    "zoning_type": "Land Zoning",
    "occupancy_status": "Occupancy Verification",
}


def _humanize_value(val):
    """Turn internal enum tokens like MIXED_COMMERCIAL into readable text."""
    if not isinstance(val, str):
        return val
    if "_" in val and val.isupper():
        return val.replace("_", " ").title()
    return val


def _format_canonical_fields(payload):
    """Convert a canonical payload dict into clean (label, value) rows for citizen UI."""
    if not isinstance(payload, dict):
        return []
    rows = []
    for key, value in payload.items():
        if key.startswith("_"):
            continue
        label = _FIELD_LABELS.get(key, key.replace("_", " ").title())
        rows.append({"label": label, "value": _humanize_value(value)})
    return rows


def home(request):
    """Unified GovBridge Hero & Live Federation Command Hub."""
    agencies = Agency.objects.all()
    schemas = CanonicalSchema.objects.all()
    recent_logs = DataExchangeLog.objects.select_related(
        "provider_agency", "schema", "citizen"
    )[:6]
    applications_qs = ServiceApplication.objects.select_related(
        "citizen", "service", "service__lead_agency"
    )
    profile = _get_profile(request.user)
    if profile and profile.role == CitizenProfile.Role.CITIZEN:
        recent_apps = applications_qs.filter(citizen=profile)[:6]
    else:
        recent_apps = applications_qs[:6]

    chain_status = verify_audit_chain()
    approved_apps = ServiceApplication.objects.filter(
        status=ServiceApplication.Status.APPROVED
    ).select_related("service")
    forms_eliminated = sum(max(a.service.traditional_steps_count - 1, 0) for a in approved_apps)

    return render(
        request,
        "services/home.html",
        {
            "agencies": agencies,
            "agency_count": agencies.count(),
            "healthy_count": agencies.filter(health_status=Agency.HealthStatus.HEALTHY).count(),
            "schema_count": schemas.count(),
            "active_consents_count": ConsentGrant.objects.filter(
                status=ConsentGrant.Status.ACTIVE
            ).count(),
            "total_exchanges": DataExchangeLog.objects.count(),
            "successful_exchanges": DataExchangeLog.objects.filter(
                status=DataExchangeLog.Status.SUCCESS
            ).count(),
            "forms_eliminated": forms_eliminated,
            "chain_status": chain_status,
            "recent_logs": recent_logs,
            "recent_apps": recent_apps,
            "services_count": GovernmentService.objects.filter(is_active=True).count(),
            "profile": profile,
        },
    )


def login_view(request):
    """Standard login page with one-click demo persona sign-in options."""
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            messages.success(request, f"Signed in as {user.get_full_name() or user.username}.")
            return redirect(request.POST.get("next") or "home")
        messages.error(request, "Invalid username or password.")

    demo_profiles = CitizenProfile.objects.select_related("user", "agency").all()
    return render(
        request,
        "services/login.html",
        {"demo_profiles": demo_profiles, "next": request.GET.get("next", "")},
    )


@require_POST
def demo_switch_user(request, username):
    """Switch quickly between seeded Citizen, Agency Officer, and Auditor personas."""
    user = get_object_or_404(User, username=username)
    login(request, user)
    messages.info(request, f"Switched active session to {user.get_full_name() or user.username}.")
    return redirect(request.META.get("HTTP_REFERER") or "home")


@require_POST
def logout_view(request):
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("home")


def citizen_portal(request):
    """Consolidated Citizen Portal: Once-Only Services, Applications & Digital Wallet/Consents."""
    active_tab = request.GET.get("tab", "services")
    if active_tab not in ("services", "wallet"):
        active_tab = "services"

    services = GovernmentService.objects.filter(is_active=True).select_related("lead_agency")
    profile = _get_profile(request.user)

    if profile and profile.role == CitizenProfile.Role.CITIZEN:
        applications = ServiceApplication.objects.filter(citizen=profile).select_related(
            "service", "citizen"
        )
    else:
        applications = ServiceApplication.objects.select_related("service", "citizen").all()

    # Wallet & consent context (for signed-in users, or previewed citizen for officers)
    target_citizen = profile
    if profile and profile.role != CitizenProfile.Role.CITIZEN and request.GET.get("national_id"):
        target_citizen = get_object_or_404(
            CitizenProfile, national_id=request.GET["national_id"].strip()
        )
    elif not target_citizen or target_citizen.role != CitizenProfile.Role.CITIZEN:
        target_citizen = CitizenProfile.objects.filter(role=CitizenProfile.Role.CITIZEN).first()

    consents = []
    wallet_records = []
    mappings = AgencyDatasetMapping.objects.filter(is_active=True).select_related(
        "agency", "schema"
    )
    if target_citizen and request.user.is_authenticated:
        consents = ConsentGrant.objects.filter(citizen=target_citizen).select_related(
            "provider_agency", "requesting_agency", "schema"
        )
        do_refresh = request.GET.get("refresh") == "1"
        for mapping in mappings:
            if do_refresh:
                res = execute_interoperable_fetch(
                    citizen=target_citizen,
                    provider_agency=mapping.agency,
                    schema=mapping.schema,
                    purpose="Citizen Once-Only Wallet Sync",
                    correlation_id=getattr(request, "correlation_id", None),
                    requesting_service="Citizen Digital Wallet",
                    require_consent=True,
                )
                wallet_records.append(
                    {
                        "mapping": mapping,
                        "result": res,
                        "fields": _format_canonical_fields(res.canonical_payload)
                        if res.success and res.canonical_payload
                        else [],
                    }
                )
            else:
                latest_success = (
                    DataExchangeLog.objects.filter(
                        citizen=target_citizen,
                        provider_agency=mapping.agency,
                        schema=mapping.schema,
                        status=DataExchangeLog.Status.SUCCESS,
                    )
                    .order_by("-sequence_number")
                    .first()
                )
                wallet_records.append(
                    {
                        "mapping": mapping,
                        "latest_log": latest_success,
                        "fields": _format_canonical_fields(
                            latest_success.canonical_payload_snapshot
                        )
                        if latest_success
                        else [],
                    }
                )

    return render(
        request,
        "services/portal.html",
        {
            "active_tab": active_tab,
            "services": services,
            "applications": applications[:20],
            "profile": profile,
            "target_citizen": target_citizen,
            "all_citizens": CitizenProfile.objects.filter(role=CitizenProfile.Role.CITIZEN),
            "consents": consents,
            "mappings": mappings,
            "wallet_records": wallet_records,
        },
    )


@login_required
@require_POST
def apply_for_service(request, code):
    """Create a multi-agency ServiceApplication and optionally grant consent + orchestrate."""
    service = get_object_or_404(GovernmentService, code=code, is_active=True)
    profile = _get_profile(request.user)
    if not profile:
        messages.error(request, "Your user account is not linked to a CitizenProfile.")
        return redirect("citizen_portal")

    target_citizen = profile
    if profile.role != CitizenProfile.Role.CITIZEN and request.POST.get("national_id"):
        target_citizen = get_object_or_404(
            CitizenProfile, national_id=request.POST["national_id"].strip()
        )

    notes = request.POST.get("applicant_notes", "").strip()
    application = create_service_application(
        citizen=target_citizen, service=service, applicant_notes=notes
    )

    if request.POST.get("auto_consent") == "1":
        grant_bundle_consents(application)
        orchestrate_application(application, correlation_id=getattr(request, "correlation_id", None))
        messages.success(
            request,
            f"Application {application.reference_number} submitted with Once-Only consent and orchestrated across agencies.",
        )
    else:
        messages.info(
            request,
            f"Draft application {application.reference_number} created. Grant consent to fetch records across agencies.",
        )

    return redirect("application_detail", app_id=application.id)


@login_required
def application_detail(request, app_id):
    """Inspect multi-agency verification workflow steps and consolidated Once-Only dossier."""
    application = get_object_or_404(
        ServiceApplication.objects.select_related("citizen", "service", "service__lead_agency"),
        id=app_id,
    )
    profile = _get_profile(request.user)
    if (
        profile
        and profile.role == CitizenProfile.Role.CITIZEN
        and application.citizen_id != profile.id
    ):
        messages.error(request, "You can only view your own service applications.")
        return redirect("citizen_portal")

    steps = application.steps.select_related(
        "agency", "schema", "exchange_log"
    ).order_by("order")

    dossier_sections = []
    if application.consolidated_data:
        schema_names = {
            s.code: s.name for s in CanonicalSchema.objects.all()
        }
        for schema_code, payload in application.consolidated_data.items():
            fields = _format_canonical_fields(payload)
            if fields:
                dossier_sections.append(
                    {
                        "title": schema_names.get(
                            schema_code, schema_code.replace("_", " ").title()
                        ),
                        "fields": fields,
                    }
                )

    return render(
        request,
        "services/application_detail.html",
        {
            "application": application,
            "steps": steps,
            "profile": profile,
            "dossier_sections": dossier_sections,
        },
    )


@login_required
@require_POST
def orchestrate_application_view(request, app_id):
    """Grant missing consents (if requested) and execute/retry cross-agency orchestration."""
    application = get_object_or_404(ServiceApplication, id=app_id)
    profile = _get_profile(request.user)
    if (
        profile
        and profile.role == CitizenProfile.Role.CITIZEN
        and application.citizen_id != profile.id
    ):
        messages.error(request, "Permission denied for this application.")
        return redirect("citizen_portal")

    if request.POST.get("grant_consents") == "1":
        granted = grant_bundle_consents(application)
        if granted:
            messages.info(request, f"Granted {granted} scoped agency consent token(s).")

    orchestrate_application(
        application, correlation_id=getattr(request, "correlation_id", None)
    )
    if application.status == ServiceApplication.Status.APPROVED:
        messages.success(
            request,
            f"All agencies verified! Application {application.reference_number} is now APPROVED.",
        )
    elif application.status == ServiceApplication.Status.CONSENT_PENDING:
        messages.warning(
            request,
            "One or more steps are blocked waiting for citizen consent.",
        )
    else:
        messages.warning(
            request,
            "Orchestration completed partially. Check queued/failed agency steps.",
        )
    return redirect("application_detail", app_id=application.id)


@login_required
@require_POST
def officer_review_application(request, app_id):
    """Allow an Agency Officer or Auditor to record a final decision/note on an application."""
    application = get_object_or_404(ServiceApplication, id=app_id)
    profile = _get_profile(request.user)
    if not profile or profile.role == CitizenProfile.Role.CITIZEN:
        messages.error(request, "Only Agency Officers or Auditors can perform officer review.")
        return redirect("application_detail", app_id=application.id)

    decision = request.POST.get("decision")
    notes = request.POST.get("officer_notes", "").strip()
    if notes:
        application.officer_notes = notes
    if decision == "APPROVE":
        application.status = ServiceApplication.Status.APPROVED
        application.completed_at = timezone.now()
        messages.success(request, f"Application {application.reference_number} manually approved.")
    elif decision == "REJECT":
        application.status = ServiceApplication.Status.REJECTED
        application.completed_at = timezone.now()
        messages.warning(request, f"Application {application.reference_number} rejected.")
    application.save(update_fields=["status", "officer_notes", "completed_at", "updated_at"])
    return redirect("application_detail", app_id=application.id)
