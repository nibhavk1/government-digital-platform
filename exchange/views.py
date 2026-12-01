from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from registry.models import Agency, CanonicalSchema

from .models import CitizenProfile, ConsentGrant


@login_required
@require_POST
def grant_consent(request):
    """Create a new scoped, time-bound ConsentGrant and return to the Wallet tab."""
    profile = getattr(request.user, "citizen_profile", None)
    citizen_nid = request.POST.get("citizen_national_id")
    target = (
        get_object_or_404(CitizenProfile, national_id=citizen_nid)
        if citizen_nid and profile and profile.role != CitizenProfile.Role.CITIZEN
        else profile
    )
    agency = get_object_or_404(Agency, code=request.POST.get("agency_code"))
    schema = get_object_or_404(CanonicalSchema, code=request.POST.get("schema_code"))
    purpose = request.POST.get("purpose", "").strip() or "Unified Service Verification"
    days = int(request.POST.get("days", 30))

    ConsentGrant.objects.create(
        citizen=target,
        provider_agency=agency,
        schema=schema,
        purpose=purpose,
        status=ConsentGrant.Status.ACTIVE,
        expires_at=timezone.now() + timedelta(days=days),
    )
    messages.success(
        request,
        f"Granted {days}-day consent for {agency.name} ({schema.name}).",
    )
    return redirect(f"{reverse('citizen_portal')}?tab=wallet&national_id={target.national_id}")


@login_required
@require_POST
def revoke_consent(request, consent_id):
    """Immediately revoke an active ConsentGrant and return to the Wallet tab."""
    consent = get_object_or_404(ConsentGrant, id=consent_id)
    profile = getattr(request.user, "citizen_profile", None)
    if (
        profile
        and profile.role == CitizenProfile.Role.CITIZEN
        and consent.citizen_id != profile.id
    ):
        messages.error(request, "You can only revoke your own consents.")
        return redirect(f"{reverse('citizen_portal')}?tab=wallet")

    consent.revoke()
    messages.warning(
        request,
        f"Consent revoked for {consent.provider_agency.name} ({consent.schema.name}).",
    )
    return redirect(
        f"{reverse('citizen_portal')}?tab=wallet&national_id={consent.citizen.national_id}"
    )
