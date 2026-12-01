import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from exchange.bus import execute_interoperable_fetch, verify_audit_chain
from exchange.models import CitizenProfile, DataExchangeLog
from registry.models import Agency, AgencyDatasetMapping, CanonicalSchema


@require_GET
def health_endpoint(request):
    """Return overall GovBridge interoperability health and per-agency circuit states."""
    agencies = [
        {
            "code": a.code,
            "name": a.name,
            "protocol": a.protocol,
            "health_status": a.health_status,
            "circuit_open": a.is_circuit_open(),
            "circuit_failures": a.circuit_failures,
            "avg_latency_ms": a.avg_latency_ms,
        }
        for a in Agency.objects.all()
    ]
    return JsonResponse(
        {
            "service": "GovBridge Interoperability Bus",
            "status": "UP",
            "correlation_id": getattr(request, "correlation_id", None),
            "agencies": agencies,
        }
    )


@require_GET
def agencies_endpoint(request):
    """List registered agencies and their active canonical schema mappings."""
    payload = []
    for agency in Agency.objects.prefetch_related("dataset_mappings__schema"):
        payload.append(
            {
                "code": agency.code,
                "name": agency.name,
                "department": agency.department,
                "protocol": agency.protocol,
                "endpoint_url": agency.endpoint_url,
                "health_status": agency.health_status,
                "schemas": [
                    {
                        "schema_code": m.schema.code,
                        "schema_name": m.schema.name,
                        "version": m.schema.version,
                        "source_identifier_field": m.source_identifier_field,
                        "field_mappings": m.field_mappings,
                    }
                    for m in agency.dataset_mappings.filter(is_active=True)
                ],
            }
        )
    return JsonResponse({"count": len(payload), "agencies": payload})


@csrf_exempt
@require_POST
def exchange_query_endpoint(request):
    """Execute a live consent-verified cross-agency query and return canonical JSON."""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    national_id = (body.get("national_id") or "").strip()
    agency_code = (body.get("agency_code") or "").strip()
    schema_code = (body.get("schema_code") or "").strip()
    purpose = (body.get("purpose") or "API Interoperability Query").strip()
    require_consent = body.get("require_consent", True)

    citizen = CitizenProfile.objects.filter(national_id=national_id).first()
    agency = Agency.objects.filter(code=agency_code).first()
    schema = CanonicalSchema.objects.filter(code=schema_code).first()

    if not citizen or not agency or not schema:
        return JsonResponse(
            {
                "error": "Missing or invalid national_id, agency_code, or schema_code.",
            },
            status=404,
        )

    result = execute_interoperable_fetch(
        citizen=citizen,
        provider_agency=agency,
        schema=schema,
        purpose=purpose,
        correlation_id=getattr(request, "correlation_id", None),
        requesting_service="GovBridge REST API v1",
        require_consent=bool(require_consent),
    )

    http_status = 200 if result.success else 403 if result.status == DataExchangeLog.Status.DENIED_NO_CONSENT else 503
    return JsonResponse(
        {
            "success": result.success,
            "status": result.status,
            "correlation_id": result.correlation_id,
            "audit_log_id": str(result.log.id),
            "audit_sequence": result.log.sequence_number,
            "record_hash": result.log.record_hash,
            "hmac_signature": result.log.hmac_signature,
            "protocol_used": agency.protocol,
            "latency_ms": result.log.latency_ms,
            "canonical_payload": result.canonical_payload,
            "raw_payload": result.raw_payload,
            "error": result.error_message or None,
        },
        status=http_status,
    )


@require_GET
def audit_verify_endpoint(request):
    """Verify the entire SHA-256 hash chain across DataExchangeLog."""
    return JsonResponse(verify_audit_chain())


@require_GET
def citizen_wallet_endpoint(request, national_id):
    """Return consolidated canonical records across all consented agencies for a citizen."""
    citizen = CitizenProfile.objects.filter(national_id=national_id).first()
    if not citizen:
        return JsonResponse({"error": "Citizen not found."}, status=404)

    records = {}
    denied = []
    for mapping in AgencyDatasetMapping.objects.filter(is_active=True).select_related(
        "agency", "schema"
    ):
        res = execute_interoperable_fetch(
            citizen=citizen,
            provider_agency=mapping.agency,
            schema=mapping.schema,
            purpose="API Unified Citizen Wallet Read",
            correlation_id=getattr(request, "correlation_id", None),
            requesting_service="GovBridge Wallet API",
            require_consent=True,
        )
        if res.success:
            records[mapping.schema.code] = res.canonical_payload
        else:
            denied.append(
                {
                    "agency": mapping.agency.code,
                    "schema": mapping.schema.code,
                    "status": res.status,
                    "reason": res.error_message,
                }
            )

    return JsonResponse(
        {
            "national_id": citizen.national_id,
            "full_name": citizen.full_name,
            "consolidated_records": records,
            "unavailable_or_unconsented": denied,
        }
    )


@require_GET
def openapi_spec(request):
    """Serve OpenAPI 3.0 specification for GovBridge Interoperability API v1."""
    spec = {
        "openapi": "3.0.3",
        "info": {
            "title": "GovBridge Government Interoperability API",
            "version": "1.0.0",
            "description": (
                "Standardized canonical data exchange, consent verification, and tamper-evident "
                "audit ledger across heterogeneous government digital platforms."
            ),
        },
        "paths": {
            "/api/v1/health/": {
                "get": {
                    "summary": "Federation & Agency Circuit-Breaker Health",
                    "responses": {"200": {"description": "Health payload"}},
                }
            },
            "/api/v1/agencies/": {
                "get": {
                    "summary": "List Registered Agencies & Canonical Field Mappings",
                    "responses": {"200": {"description": "Agencies list"}},
                }
            },
            "/api/v1/exchange/query/": {
                "post": {
                    "summary": "Execute Consent-Checked Canonical Cross-Agency Query",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["national_id", "agency_code", "schema_code"],
                                    "properties": {
                                        "national_id": {"type": "string", "example": "NID-2026-88412"},
                                        "agency_code": {"type": "string", "example": "tax-revenue"},
                                        "schema_code": {"type": "string", "example": "tax_clearance"},
                                        "purpose": {"type": "string", "example": "Business Permit"},
                                        "require_consent": {"type": "boolean", "default": True},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Normalized canonical response + audit hash"},
                        "403": {"description": "Denied due to missing citizen consent"},
                        "503": {"description": "Agency offline / circuit breaker open"},
                    },
                }
            },
            "/api/v1/audit/verify/": {
                "get": {
                    "summary": "Verify SHA-256 Tamper-Evident Audit Ledger Chain",
                    "responses": {"200": {"description": "Verification status"}},
                }
            },
            "/api/v1/citizens/{national_id}/wallet/": {
                "get": {
                    "summary": "Aggregate Once-Only Citizen Dossier Across Consented Agencies",
                    "parameters": [
                        {
                            "name": "national_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {"200": {"description": "Consolidated canonical records"}},
                }
            },
        },
    }
    return JsonResponse(spec)
