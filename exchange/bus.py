import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.utils import timezone

from registry.adapters import (
    AdapterError,
    AgencyUnavailableError,
    simulate_agency_fetch,
)
from registry.models import Agency, CanonicalSchema

from .models import CitizenProfile, ConsentGrant, DataExchangeLog


@dataclass
class ExchangeResult:
    """Structured outcome from executing an interoperable cross-agency query."""

    success: bool
    status: str
    correlation_id: str
    log: DataExchangeLog
    raw_payload: str = ""
    canonical_payload: dict[str, Any] | None = None
    error_message: str = ""


def compute_hmac_signature(
    secret: str,
    correlation_id: str,
    national_id: str,
    agency_code: str,
    schema_code: str,
) -> str:
    """Sign the cross-agency request envelope with HMAC-SHA256."""
    message = f"{correlation_id}|{national_id}|{agency_code}|{schema_code}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def compute_log_hash(
    *,
    sequence_number: int,
    correlation_id: str,
    citizen_national_id: str,
    provider_agency_code: str,
    schema_code: str,
    status: str,
    hmac_signature: str,
    canonical_payload: dict[str, Any],
    prev_hash: str,
) -> str:
    """Compute a deterministic SHA-256 hash linking this log entry to the previous entry."""
    body = json.dumps(
        {
            "seq": sequence_number,
            "corr": correlation_id,
            "nid": citizen_national_id,
            "agency": provider_agency_code,
            "schema": schema_code,
            "status": status,
            "sig": hmac_signature,
            "canonical": canonical_payload,
            "prev": prev_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def find_active_consent(
    citizen: CitizenProfile, provider_agency: Agency, schema: CanonicalSchema
) -> ConsentGrant | None:
    """Return the most recent valid ConsentGrant for a citizen/agency/schema tuple."""
    candidates = ConsentGrant.objects.filter(
        citizen=citizen,
        provider_agency=provider_agency,
        schema=schema,
        status=ConsentGrant.Status.ACTIVE,
    ).order_by("-granted_at")
    for grant in candidates:
        if grant.is_valid():
            return grant
    return None


@transaction.atomic
def _append_audit_log(
    *,
    correlation_id: str,
    citizen: CitizenProfile,
    requesting_service: str,
    provider_agency: Agency,
    schema: CanonicalSchema,
    consent: ConsentGrant | None,
    status: str,
    latency_ms: int,
    hmac_signature: str,
    request_summary: dict[str, Any],
    raw_payload: str = "",
    canonical_payload: dict[str, Any] | None = None,
) -> DataExchangeLog:
    """Append a tamper-evident hash-chained entry to the DataExchangeLog ledger."""
    latest = DataExchangeLog.objects.select_for_update().order_by("-sequence_number").first()
    next_seq = (latest.sequence_number + 1) if latest else 1
    prev_hash = latest.record_hash if latest else "GENESIS"
    canonical_clean = canonical_payload or {}

    record_hash = compute_log_hash(
        sequence_number=next_seq,
        correlation_id=correlation_id,
        citizen_national_id=citizen.national_id,
        provider_agency_code=provider_agency.code,
        schema_code=schema.code,
        status=status,
        hmac_signature=hmac_signature,
        canonical_payload=canonical_clean,
        prev_hash=prev_hash,
    )

    return DataExchangeLog.objects.create(
        sequence_number=next_seq,
        correlation_id=correlation_id,
        citizen=citizen,
        requesting_service=requesting_service,
        provider_agency=provider_agency,
        schema=schema,
        consent=consent,
        status=status,
        protocol_used=provider_agency.protocol,
        latency_ms=latency_ms,
        hmac_signature=hmac_signature,
        request_summary=request_summary,
        raw_payload_snapshot=raw_payload,
        canonical_payload_snapshot=canonical_clean,
        prev_hash=prev_hash,
        record_hash=record_hash,
        created_at=timezone.now(),
    )


def execute_interoperable_fetch(
    *,
    citizen: CitizenProfile,
    provider_agency: Agency,
    schema: CanonicalSchema,
    purpose: str,
    correlation_id: str | None = None,
    requesting_service: str = "GovBridge Unified Portal",
    require_consent: bool = True,
) -> ExchangeResult:
    """
    Execute a consent-checked, HMAC-signed, protocol-normalized cross-agency data fetch
    and record the outcome in the tamper-evident hash-chained audit ledger.
    """
    corr_id = correlation_id or f"corr-{uuid.uuid4().hex[:12]}"
    signature = compute_hmac_signature(
        provider_agency.api_key_secret,
        corr_id,
        citizen.national_id,
        provider_agency.code,
        schema.code,
    )
    request_summary = {
        "national_id": citizen.national_id,
        "purpose": purpose,
        "requesting_service": requesting_service,
        "require_consent": require_consent,
    }

    consent = find_active_consent(citizen, provider_agency, schema)
    if require_consent and not consent:
        msg = (
            f"Citizen {citizen.national_id} has not granted active consent for "
            f"{provider_agency.name} ({schema.name})."
        )
        log = _append_audit_log(
            correlation_id=corr_id,
            citizen=citizen,
            requesting_service=requesting_service,
            provider_agency=provider_agency,
            schema=schema,
            consent=None,
            status=DataExchangeLog.Status.DENIED_NO_CONSENT,
            latency_ms=4,
            hmac_signature=signature,
            request_summary=request_summary,
            canonical_payload={"error": msg},
        )
        return ExchangeResult(
            success=False,
            status=DataExchangeLog.Status.DENIED_NO_CONSENT,
            correlation_id=corr_id,
            log=log,
            error_message=msg,
        )

    try:
        raw_payload, canonical_payload, latency_ms = simulate_agency_fetch(
            provider_agency, schema, citizen.national_id
        )
    except AgencyUnavailableError as exc:
        log = _append_audit_log(
            correlation_id=corr_id,
            citizen=citizen,
            requesting_service=requesting_service,
            provider_agency=provider_agency,
            schema=schema,
            consent=consent,
            status=DataExchangeLog.Status.FAILED_AGENCY_OFFLINE,
            latency_ms=0,
            hmac_signature=signature,
            request_summary=request_summary,
            canonical_payload={"error": str(exc)},
        )
        return ExchangeResult(
            success=False,
            status=DataExchangeLog.Status.FAILED_AGENCY_OFFLINE,
            correlation_id=corr_id,
            log=log,
            error_message=str(exc),
        )
    except AdapterError as exc:
        log = _append_audit_log(
            correlation_id=corr_id,
            citizen=citizen,
            requesting_service=requesting_service,
            provider_agency=provider_agency,
            schema=schema,
            consent=consent,
            status=DataExchangeLog.Status.FAILED_SCHEMA_ERROR,
            latency_ms=provider_agency.avg_latency_ms,
            hmac_signature=signature,
            request_summary=request_summary,
            canonical_payload={"error": str(exc)},
        )
        return ExchangeResult(
            success=False,
            status=DataExchangeLog.Status.FAILED_SCHEMA_ERROR,
            correlation_id=corr_id,
            log=log,
            error_message=str(exc),
        )

    log = _append_audit_log(
        correlation_id=corr_id,
        citizen=citizen,
        requesting_service=requesting_service,
        provider_agency=provider_agency,
        schema=schema,
        consent=consent,
        status=DataExchangeLog.Status.SUCCESS,
        latency_ms=latency_ms,
        hmac_signature=signature,
        request_summary=request_summary,
        raw_payload=raw_payload,
        canonical_payload=canonical_payload,
    )
    return ExchangeResult(
        success=True,
        status=DataExchangeLog.Status.SUCCESS,
        correlation_id=corr_id,
        log=log,
        raw_payload=raw_payload,
        canonical_payload=canonical_payload,
    )


def verify_audit_chain() -> dict[str, Any]:
    """
    Recompute and verify every link in the DataExchangeLog SHA-256 hash chain.
    Detects any tampering or broken links across historical exchanges.
    """
    logs = list(
        DataExchangeLog.objects.select_related(
            "citizen", "provider_agency", "schema"
        ).order_by("sequence_number")
    )
    expected_prev = "GENESIS"
    for entry in logs:
        if entry.prev_hash != expected_prev:
            return {
                "valid": False,
                "total_checked": len(logs),
                "broken_sequence": entry.sequence_number,
                "reason": f"Broken prev_hash link at sequence #{entry.sequence_number}.",
            }
        nid = entry.citizen.national_id if entry.citizen else ""
        recomputed = compute_log_hash(
            sequence_number=entry.sequence_number,
            correlation_id=entry.correlation_id,
            citizen_national_id=nid,
            provider_agency_code=entry.provider_agency.code,
            schema_code=entry.schema.code,
            status=entry.status,
            hmac_signature=entry.hmac_signature,
            canonical_payload=entry.canonical_payload_snapshot or {},
            prev_hash=entry.prev_hash,
        )
        if recomputed != entry.record_hash:
            return {
                "valid": False,
                "total_checked": len(logs),
                "broken_sequence": entry.sequence_number,
                "reason": f"Record hash mismatch (tampered payload) at sequence #{entry.sequence_number}.",
            }
        expected_prev = entry.record_hash

    return {
        "valid": True,
        "total_checked": len(logs),
        "broken_sequence": None,
        "head_hash": expected_prev,
        "reason": "All audit ledger hashes verified intact.",
    }
