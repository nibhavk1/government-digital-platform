# GovBridge — National Digital Service Interoperability & Once-Only Gateway

**GovBridge** is a Django web application and interoperability bus designed to solve **system fragmentation and lack of interoperability among government digital platforms**.

Instead of forcing citizens to re-submit identical documents across isolated ministries (Civil Registry, Tax & Revenue, Health & Social Security, Transport & Licensing, and Municipal Records) running incompatible protocols (`LEGACY_XML`, `SOAP_ENVELOPE`, `REST_JSON`), GovBridge provides a unified **Canonical Adapter Layer**, **Consent Ledger**, **Once-Only Service Orchestrator**, and **Tamper-Evident Audit Chain**.

---

## Key Architectural Features

1. **Heterogeneous Protocol Adapters & Canonical Schema Engine (`registry/`)**
   - Connects simulated legacy XML feeds, SOAP/WSDL envelopes, and modern REST/JSON APIs.
   - Applies declarative dotted-path `AgencyDatasetMapping` rules to normalize disparate agency payloads into standardized `CanonicalSchema` contracts (`citizen_identity`, `tax_clearance`, `health_coverage`, `vehicle_license`, `property_residency`).
   - Built-in **Circuit Breaker** & agency health simulator (`HEALTHY`, `DEGRADED`, `OFFLINE`).

2. **Consent-First Interoperability Bus & Hash-Chained Audit Ledger (`exchange/`)**
   - Every cross-agency data fetch enforces an active, scoped, time-bound `ConsentGrant`.
   - Requests are signed with **HMAC-SHA256** (`X-Correlation-ID` tracked end-to-end via middleware).
   - Every transaction (success, consent denial, or agency outage) is recorded in `DataExchangeLog` using a **SHA-256 hash chain** (`prev_hash` -> `record_hash`) verifiable via `verify_audit_chain()` and `/api/v1/audit/verify/`.

3. **Unified "Once-Only" Citizen Service Orchestrator (`services/`)**
   - Multi-agency life-event bundles (e.g., *Small Business Permit & Tax Clearance*, *Family Healthcare Enrollment*, *Driver License Renewal*, *Affordable Housing & Utility Relief*).
   - Automatically handles `CONSENT_PENDING`, `RETRY_QUEUED` (when an agency is offline), and `APPROVED` states, consolidating canonical records into one dossier.

4. **Standardized REST Interoperability API v1 (`api/`)**
   - `GET /api/v1/health/` — Federation & agency circuit-breaker status
   - `GET /api/v1/agencies/` — Registered agencies and canonical field mappings
   - `POST /api/v1/exchange/query/` — Live consent-verified canonical query
   - `GET /api/v1/audit/verify/` — Cryptographic hash-chain verification proof
   - `GET /api/v1/citizens/<national_id>/wallet/` — Consolidated Once-Only citizen dossier
   - `GET /api/v1/openapi.json` — OpenAPI 3.0.3 schema specification (interactive tester integrated in `/interoperability/?tab=api`)

---

## Setup & Running Locally

```bash
# 1. Activate virtual environment (or create one & install requirements)
source .venv/bin/activate
# pip install -r requirements.txt

# 2. Apply database migrations
python manage.py migrate

# 3. Seed agencies, XML/SOAP/JSON datasets, services, and demo personas
python manage.py seed_govbridge

# 4. Run the automated test suite
python manage.py test

# 5. Start the development server
python manage.py runserver
```

### Demo Personas (Password: `demo1234`)
- **Aarav Sharma** (`aarav` / `NID-2026-88412`) — Citizen with pre-verified Once-Only business bundle
- **Meera Nair** (`meera` / `NID-2026-44109`) — Citizen with draft renewal to demonstrate consent gating
- **Priya Verma** (`officer_tax`) — Revenue & Tax Authority Officer
- **Rohan Kulkarni** (`auditor`) — Compliance Auditor & Django Admin superuser
