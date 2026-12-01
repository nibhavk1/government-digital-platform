import json
import xml.etree.ElementTree as ET
from typing import Any

from .models import Agency, AgencyCitizenRecord, AgencyDatasetMapping, CanonicalSchema


class AdapterError(Exception):
    """Base error raised during protocol parsing or canonical normalization."""


class AgencyUnavailableError(AdapterError):
    """Raised when a target agency is offline or its circuit breaker is open."""


class RecordNotFoundError(AdapterError):
    """Raised when the source agency holds no record for the requested citizen."""


def _strip_ns(tag: str) -> str:
    """Strip XML namespace URI prefix from a tag name."""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _xml_element_to_dict(element: ET.Element) -> Any:
    """Recursively convert an XML Element into nested Python dictionaries/lists."""
    children = list(element)
    if not children:
        text = (element.text or "").strip()
        return text

    result: dict[str, Any] = {}
    for child in children:
        key = _strip_ns(child.tag)
        value = _xml_element_to_dict(child)
        if key in result:
            if not isinstance(result[key], list):
                result[key] = [result[key]]
            result[key].append(value)
        else:
            result[key] = value
    return result


def parse_raw_payload(raw_text: str, protocol: str) -> dict[str, Any]:
    """Parse raw JSON, legacy XML, or SOAP XML envelope into a normalized nested dict."""
    if not raw_text or not raw_text.strip():
        raise AdapterError("Empty payload returned by agency adapter.")

    if protocol == Agency.Protocol.REST_JSON:
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise AdapterError(f"Invalid JSON payload: {exc}") from exc
        if not isinstance(parsed, dict):
            raise AdapterError("Expected top-level JSON object from REST adapter.")
        return parsed

    if protocol in (Agency.Protocol.LEGACY_XML, Agency.Protocol.SOAP_ENVELOPE):
        try:
            root = ET.fromstring(raw_text)
        except ET.ParseError as exc:
            raise AdapterError(f"Malformed XML payload: {exc}") from exc

        parsed = _xml_element_to_dict(root)
        if not isinstance(parsed, dict):
            raise AdapterError("Expected XML element structure.")

        if protocol == Agency.Protocol.SOAP_ENVELOPE:
            # Unwrap Envelope -> Body -> first response element if present
            body = parsed.get("Body") if isinstance(parsed.get("Body"), dict) else parsed
            if isinstance(body, dict) and len(body) == 1:
                inner = next(iter(body.values()))
                if isinstance(inner, dict):
                    return inner
            return body
        return parsed

    raise AdapterError(f"Unsupported adapter protocol: {protocol}")


def extract_dot_path(data: dict[str, Any], path: str) -> Any:
    """Resolve a dotted key path (e.g. 'Taxpayer.Compliance.Status') from a nested dict."""
    current: Any = data
    for segment in path.split("."):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        else:
            return None
    return current


def normalize_to_canonical(raw_text: str, mapping: AgencyDatasetMapping) -> dict[str, Any]:
    """
    Transform a heterogeneous agency payload (JSON/XML/SOAP) into a unified canonical record
    according to the registered AgencyDatasetMapping.
    """
    parsed = parse_raw_payload(raw_text, mapping.agency.protocol)
    canonical_data: dict[str, Any] = {}
    missing_fields: list[str] = []

    for canonical_field, source_path in mapping.field_mappings.items():
        value = extract_dot_path(parsed, source_path)
        if value is None or value == "":
            missing_fields.append(canonical_field)
        canonical_data[canonical_field] = value

    for required_field in mapping.schema.required_fields:
        if required_field not in canonical_data and required_field not in missing_fields:
            missing_fields.append(required_field)

    canonical_data["_adapter_meta"] = {
        "source_agency": mapping.agency.code,
        "source_agency_name": mapping.agency.name,
        "protocol": mapping.agency.protocol,
        "schema": mapping.schema.code,
        "schema_version": mapping.schema.version,
        "source_identifier_field": mapping.source_identifier_field,
        "missing_required_fields": missing_fields,
        "completeness_pct": round(
            100
            * (len(mapping.schema.required_fields) - len(missing_fields))
            / max(len(mapping.schema.required_fields), 1)
        ),
    }
    return canonical_data


def simulate_agency_fetch(
    agency: Agency, schema: CanonicalSchema, national_id: str
) -> tuple[str, dict[str, Any], int]:
    """
    Simulate fetching a citizen's record from an agency adapter with circuit-breaker checks
    and protocol normalization. Returns (raw_payload, canonical_payload, latency_ms).
    """
    if agency.is_circuit_open():
        agency.record_failure()
        raise AgencyUnavailableError(
            f"Agency '{agency.name}' is currently {agency.get_health_status_display()} "
            f"(circuit open; queued for retry)."
        )

    mapping = AgencyDatasetMapping.objects.filter(
        agency=agency, schema=schema, is_active=True
    ).first()
    if not mapping:
        raise AdapterError(
            f"No active canonical mapping registered for {agency.code} -> {schema.code}."
        )

    record = AgencyCitizenRecord.objects.filter(
        agency=agency, schema=schema, national_id=national_id
    ).first()
    if not record:
        raise RecordNotFoundError(
            f"No record found at {agency.name} for National ID {national_id}."
        )

    canonical = normalize_to_canonical(record.raw_payload, mapping)
    latency_ms = agency.avg_latency_ms
    if agency.health_status == Agency.HealthStatus.DEGRADED:
        latency_ms = agency.avg_latency_ms * 4

    agency.record_success()
    return record.raw_payload, canonical, latency_ms
