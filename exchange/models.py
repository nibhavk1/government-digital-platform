import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from registry.models import Agency, CanonicalSchema


def default_consent_expiry():
    return timezone.now() + timedelta(days=30)


class CitizenProfile(models.Model):
    """Unified identity profile linking platform users to federated agency records."""

    class Role(models.TextChoices):
        CITIZEN = "CITIZEN", "Citizen"
        OFFICER = "OFFICER", "Agency Officer"
        AUDITOR = "AUDITOR", "Compliance Auditor"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="citizen_profile",
    )
    national_id = models.CharField(max_length=64, unique=True, db_index=True)
    full_name = models.CharField(max_length=150)
    email = models.EmailField()
    phone = models.CharField(max_length=32, blank=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.CITIZEN)
    agency = models.ForeignKey(
        Agency,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="officers",
        help_text="Assigned agency if user is an Agency Officer.",
    )

    class Meta:
        ordering = ["full_name"]

    def __str__(self) -> str:
        return f"{self.full_name} ({self.national_id} - {self.role})"


class ConsentGrant(models.Model):
    """Explicit, scoped, time-bound citizen consent for cross-agency data sharing."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        REVOKED = "REVOKED", "Revoked"
        EXPIRED = "EXPIRED", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    citizen = models.ForeignKey(
        CitizenProfile, on_delete=models.CASCADE, related_name="consents"
    )
    requesting_agency = models.ForeignKey(
        Agency,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="incoming_consents",
        help_text="Null indicates the unified GovBridge Citizen Portal.",
    )
    provider_agency = models.ForeignKey(
        Agency, on_delete=models.CASCADE, related_name="outgoing_consents"
    )
    schema = models.ForeignKey(
        CanonicalSchema, on_delete=models.CASCADE, related_name="consents"
    )
    purpose = models.CharField(max_length=255)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ACTIVE
    )
    granted_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(default=default_consent_expiry)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-granted_at"]

    def __str__(self) -> str:
        return f"{self.citizen.national_id}: {self.provider_agency.code}/{self.schema.code} ({self.status})"

    def is_valid(self) -> bool:
        """Check whether consent is currently active and unexpired."""
        if self.status != self.Status.ACTIVE:
            return False
        if self.expires_at <= timezone.now():
            self.status = self.Status.EXPIRED
            self.save(update_fields=["status"])
            return False
        return True

    def revoke(self) -> None:
        """Revoke citizen consent immediately."""
        self.status = self.Status.REVOKED
        self.revoked_at = timezone.now()
        self.save(update_fields=["status", "revoked_at"])


class DataExchangeLog(models.Model):
    """Immutable, SHA-256 hash-chained audit ledger of every cross-agency data query."""

    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Success"
        DENIED_NO_CONSENT = "DENIED_NO_CONSENT", "Denied (No Active Consent)"
        FAILED_AGENCY_OFFLINE = "FAILED_AGENCY_OFFLINE", "Failed (Agency Offline / Circuit Open)"
        FAILED_SCHEMA_ERROR = "FAILED_SCHEMA_ERROR", "Failed (Adapter / Record Error)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sequence_number = models.PositiveIntegerField(unique=True)
    correlation_id = models.CharField(max_length=64, db_index=True)
    citizen = models.ForeignKey(
        CitizenProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exchange_logs",
    )
    requesting_service = models.CharField(max_length=120, default="GovBridge Portal")
    provider_agency = models.ForeignKey(
        Agency, on_delete=models.CASCADE, related_name="exchange_logs"
    )
    schema = models.ForeignKey(
        CanonicalSchema, on_delete=models.CASCADE, related_name="exchange_logs"
    )
    consent = models.ForeignKey(
        ConsentGrant,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exchange_logs",
    )
    status = models.CharField(max_length=32, choices=Status.choices)
    protocol_used = models.CharField(max_length=32)
    latency_ms = models.PositiveIntegerField(default=0)
    hmac_signature = models.CharField(max_length=128)
    request_summary = models.JSONField(default=dict)
    raw_payload_snapshot = models.TextField(blank=True)
    canonical_payload_snapshot = models.JSONField(default=dict, blank=True)
    prev_hash = models.CharField(max_length=64)
    record_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-sequence_number"]

    def __str__(self) -> str:
        return f"#{self.sequence_number} {self.provider_agency.code}/{self.schema.code} [{self.status}]"
