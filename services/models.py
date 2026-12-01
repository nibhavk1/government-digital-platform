import uuid

from django.db import models

from exchange.models import CitizenProfile, DataExchangeLog
from registry.models import Agency, CanonicalSchema


class GovernmentService(models.Model):
    """Unified life-event or public service bundle orchestrating multiple siloed agencies."""

    class Category(models.TextChoices):
        BUSINESS = "BUSINESS", "Business & Licensing"
        FAMILY_HEALTH = "FAMILY_HEALTH", "Family & Healthcare"
        TRANSPORT = "TRANSPORT", "Transport & Mobility"
        HOUSING = "HOUSING", "Housing & Social Welfare"

    code = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=160)
    category = models.CharField(
        max_length=24, choices=Category.choices, default=Category.BUSINESS
    )
    lead_agency = models.ForeignKey(
        Agency, on_delete=models.PROTECT, related_name="lead_services"
    )
    sla_hours = models.PositiveIntegerField(default=24)
    traditional_steps_count = models.PositiveIntegerField(
        default=5,
        help_text="Number of separate physical/portal forms required prior to GovBridge.",
    )
    description = models.TextField()
    required_verifications = models.JSONField(
        default=list,
        help_text="Ordered list of {agency_code, schema_code, step_title} specs.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class ServiceApplication(models.Model):
    """Once-only citizen application that orchestrates cross-agency verification."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        CONSENT_PENDING = "CONSENT_PENDING", "Awaiting Citizen Consent"
        IN_PROGRESS = "IN_PROGRESS", "Orchestrating Verification"
        ACTION_REQUIRED = "ACTION_REQUIRED", "Action / Retry Needed"
        APPROVED = "APPROVED", "Approved & Issued"
        REJECTED = "REJECTED", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference_number = models.CharField(max_length=32, unique=True, db_index=True)
    citizen = models.ForeignKey(
        CitizenProfile, on_delete=models.CASCADE, related_name="applications"
    )
    service = models.ForeignKey(
        GovernmentService, on_delete=models.PROTECT, related_name="applications"
    )
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.CONSENT_PENDING
    )
    applicant_notes = models.TextField(blank=True)
    consolidated_data = models.JSONField(
        default=dict,
        blank=True,
        help_text="Merged canonical data collected once across agencies.",
    )
    officer_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.reference_number} - {self.service.name} [{self.status}]"


class VerificationStep(models.Model):
    """Individual agency verification task inside a ServiceApplication workflow."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        VERIFIED = "VERIFIED", "Verified"
        BLOCKED_CONSENT = "BLOCKED_CONSENT", "Blocked (Consent Missing)"
        RETRY_QUEUED = "RETRY_QUEUED", "Queued for Retry (Agency Unavailable)"
        FAILED = "FAILED", "Verification Failed"

    application = models.ForeignKey(
        ServiceApplication, on_delete=models.CASCADE, related_name="steps"
    )
    order = models.PositiveIntegerField(default=1)
    step_title = models.CharField(max_length=160)
    agency = models.ForeignKey(
        Agency, on_delete=models.PROTECT, related_name="verification_steps"
    )
    schema = models.ForeignKey(
        CanonicalSchema, on_delete=models.PROTECT, related_name="verification_steps"
    )
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.PENDING
    )
    exchange_log = models.ForeignKey(
        DataExchangeLog,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verification_steps",
    )
    verified_data = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self) -> str:
        return f"{self.application.reference_number} #{self.order} {self.step_title} [{self.status}]"
