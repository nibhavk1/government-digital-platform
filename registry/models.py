from datetime import timedelta

from django.db import models
from django.utils import timezone


class Agency(models.Model):
    """Registered government department or legacy platform connected to GovBridge."""

    class Protocol(models.TextChoices):
        REST_JSON = "REST_JSON", "Modern REST / JSON"
        LEGACY_XML = "LEGACY_XML", "Legacy XML Feed"
        SOAP_ENVELOPE = "SOAP_ENVELOPE", "SOAP / WSDL XML Envelope"

    class HealthStatus(models.TextChoices):
        HEALTHY = "HEALTHY", "Healthy"
        DEGRADED = "DEGRADED", "Degraded (High Latency)"
        OFFLINE = "OFFLINE", "Offline / Circuit Open"

    code = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=150)
    department = models.CharField(max_length=150)
    protocol = models.CharField(
        max_length=24, choices=Protocol.choices, default=Protocol.REST_JSON
    )
    endpoint_url = models.URLField(max_length=300)
    api_key_secret = models.CharField(
        max_length=128,
        help_text="Shared HMAC-SHA256 secret used to sign interoperable exchange envelopes.",
    )
    health_status = models.CharField(
        max_length=16, choices=HealthStatus.choices, default=HealthStatus.HEALTHY
    )
    avg_latency_ms = models.PositiveIntegerField(default=85)
    circuit_failures = models.PositiveIntegerField(default=0)
    circuit_open_until = models.DateTimeField(null=True, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "Agencies"
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_protocol_display()})"

    def is_circuit_open(self) -> bool:
        """Return True if the agency is offline or its circuit breaker is currently open."""
        if self.health_status == self.HealthStatus.OFFLINE:
            return True
        if self.circuit_open_until and self.circuit_open_until > timezone.now():
            return True
        return False

    def record_failure(self) -> None:
        """Increment failure counter and open circuit breaker after threshold."""
        self.circuit_failures += 1
        if self.circuit_failures >= 3:
            self.circuit_open_until = timezone.now() + timedelta(minutes=5)
        self.save(update_fields=["circuit_failures", "circuit_open_until"])

    def record_success(self) -> None:
        """Reset circuit breaker failure counter on successful response."""
        if self.circuit_failures or self.circuit_open_until:
            self.circuit_failures = 0
            self.circuit_open_until = None
            self.save(update_fields=["circuit_failures", "circuit_open_until"])


class CanonicalSchema(models.Model):
    """Standardized national data contract shared across all federated agencies."""

    code = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=150)
    version = models.CharField(max_length=20, default="1.0")
    required_fields = models.JSONField(
        default=list,
        help_text="List of canonical field names expected after adapter normalization.",
    )
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} (v{self.version})"


class AgencyDatasetMapping(models.Model):
    """Declarative transformation mapping an agency's native schema to a CanonicalSchema."""

    agency = models.ForeignKey(
        Agency, on_delete=models.CASCADE, related_name="dataset_mappings"
    )
    schema = models.ForeignKey(
        CanonicalSchema, on_delete=models.CASCADE, related_name="agency_mappings"
    )
    source_identifier_field = models.CharField(
        max_length=100,
        help_text="Agency-specific citizen identifier field name (e.g. ssn_num, taxpayer_tin).",
    )
    field_mappings = models.JSONField(
        default=dict,
        help_text="Dictionary mapping canonical_field -> dotted source path in the agency payload.",
    )
    sample_raw_payload = models.TextField(
        blank=True,
        help_text="Example raw XML, SOAP, or JSON payload produced by this agency.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("agency", "schema")
        ordering = ["agency__name", "schema__name"]

    def __str__(self) -> str:
        return f"{self.agency.code} -> {self.schema.code}"


class AgencyCitizenRecord(models.Model):
    """Authoritative source record stored in each agency's native format (JSON/XML/SOAP)."""

    agency = models.ForeignKey(
        Agency, on_delete=models.CASCADE, related_name="citizen_records"
    )
    schema = models.ForeignKey(
        CanonicalSchema, on_delete=models.CASCADE, related_name="citizen_records"
    )
    national_id = models.CharField(max_length=64, db_index=True)
    raw_payload = models.TextField(
        help_text="Raw native payload (JSON, XML, or SOAP envelope) held by the source agency."
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("agency", "schema", "national_id")
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return f"{self.national_id} @ {self.agency.code} ({self.schema.code})"
