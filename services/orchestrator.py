import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from exchange.bus import execute_interoperable_fetch, find_active_consent
from exchange.models import CitizenProfile, ConsentGrant, DataExchangeLog
from registry.models import Agency, CanonicalSchema

from .models import GovernmentService, ServiceApplication, VerificationStep


def _next_reference_number() -> str:
    year = timezone.now().year
    suffix = uuid.uuid4().hex[:6].upper()
    return f"APP-{year}-{suffix}"


@transaction.atomic
def create_service_application(
    *,
    citizen: CitizenProfile,
    service: GovernmentService,
    applicant_notes: str = "",
) -> ServiceApplication:
    """Instantiate a multi-agency ServiceApplication and its verification workflow steps."""
    app = ServiceApplication.objects.create(
        reference_number=_next_reference_number(),
        citizen=citizen,
        service=service,
        status=ServiceApplication.Status.CONSENT_PENDING,
        applicant_notes=applicant_notes,
    )

    for idx, spec in enumerate(service.required_verifications, start=1):
        agency = Agency.objects.get(code=spec["agency_code"])
        schema = CanonicalSchema.objects.get(code=spec["schema_code"])
        VerificationStep.objects.create(
            application=app,
            order=idx,
            step_title=spec.get("step_title") or f"{agency.name} ({schema.name})",
            agency=agency,
            schema=schema,
            status=VerificationStep.Status.PENDING,
        )

    return app


@transaction.atomic
def grant_bundle_consents(application: ServiceApplication, days_valid: int = 30) -> int:
    """Grant active consent for all missing agency/schema pairs required by this application."""
    created_count = 0
    for step in application.steps.select_related("agency", "schema"):
        existing = find_active_consent(application.citizen, step.agency, step.schema)
        if not existing:
            ConsentGrant.objects.create(
                citizen=application.citizen,
                requesting_agency=application.service.lead_agency,
                provider_agency=step.agency,
                schema=step.schema,
                purpose=f"{application.service.name} ({application.reference_number})",
                status=ConsentGrant.Status.ACTIVE,
                expires_at=timezone.now() + timedelta(days=days_valid),
            )
            created_count += 1
    return created_count


def orchestrate_application(
    application: ServiceApplication, correlation_id: str | None = None
) -> ServiceApplication:
    """
    Execute or resume cross-agency verification across all non-verified steps.
    Aggregates canonical payloads into `consolidated_data` (Once-Only principle).
    """
    corr_base = correlation_id or f"orch-{application.reference_number.lower()}"
    application.status = ServiceApplication.Status.IN_PROGRESS
    application.save(update_fields=["status", "updated_at"])

    consolidated = dict(application.consolidated_data or {})
    steps = list(application.steps.select_related("agency", "schema").order_by("order"))

    for step in steps:
        if step.status == VerificationStep.Status.VERIFIED and step.verified_data:
            consolidated[step.schema.code] = step.verified_data
            continue

        result = execute_interoperable_fetch(
            citizen=application.citizen,
            provider_agency=step.agency,
            schema=step.schema,
            purpose=f"{application.service.name} ({application.reference_number})",
            correlation_id=f"{corr_base}-s{step.order}",
            requesting_service=f"Service Orchestrator: {application.service.code}",
            require_consent=True,
        )
        step.exchange_log = result.log

        if result.success and result.canonical_payload is not None:
            step.status = VerificationStep.Status.VERIFIED
            step.verified_data = result.canonical_payload
            step.error_message = ""
            consolidated[step.schema.code] = result.canonical_payload
        elif result.status == DataExchangeLog.Status.DENIED_NO_CONSENT:
            step.status = VerificationStep.Status.BLOCKED_CONSENT
            step.error_message = result.error_message
        elif result.status == DataExchangeLog.Status.FAILED_AGENCY_OFFLINE:
            step.status = VerificationStep.Status.RETRY_QUEUED
            step.error_message = result.error_message
        else:
            step.status = VerificationStep.Status.FAILED
            step.error_message = result.error_message

        step.save(
            update_fields=[
                "status",
                "exchange_log",
                "verified_data",
                "error_message",
                "updated_at",
            ]
        )

    all_statuses = [s.status for s in steps]
    application.consolidated_data = consolidated

    if all(st == VerificationStep.Status.VERIFIED for st in all_statuses):
        application.status = ServiceApplication.Status.APPROVED
        application.completed_at = timezone.now()
    elif any(st == VerificationStep.Status.BLOCKED_CONSENT for st in all_statuses):
        application.status = ServiceApplication.Status.CONSENT_PENDING
    elif any(
        st in (VerificationStep.Status.RETRY_QUEUED, VerificationStep.Status.FAILED)
        for st in all_statuses
    ):
        application.status = ServiceApplication.Status.ACTION_REQUIRED
    else:
        application.status = ServiceApplication.Status.IN_PROGRESS

    application.save(
        update_fields=["consolidated_data", "status", "completed_at", "updated_at"]
    )
    return application
