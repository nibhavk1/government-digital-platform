import json

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction

from exchange.models import CitizenProfile, ConsentGrant
from registry.models import (
    Agency,
    AgencyCitizenRecord,
    AgencyDatasetMapping,
    CanonicalSchema,
)
from services.models import GovernmentService, ServiceApplication
from services.orchestrator import (
    create_service_application,
    grant_bundle_consents,
    orchestrate_application,
)


class Command(BaseCommand):
    help = "Seed GovBridge with federated agencies, schemas, XML/SOAP/JSON records, services, and demo personas."

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write("Seeding GovBridge interoperability environment...")

        # 1. Agencies across heterogeneous protocols
        agencies_spec = [
            {
                "code": "civil-registry",
                "name": "National Civil Registry",
                "department": "Ministry of Interior",
                "protocol": Agency.Protocol.LEGACY_XML,
                "endpoint_url": "https://civil-registry.gov.internal/xml/v1/citizen",
                "api_key_secret": "secret-civil-hmac-2026",
                "avg_latency_ms": 95,
                "description": "Legacy mainframe XML feed storing authoritative citizen identity & birth records.",
            },
            {
                "code": "tax-revenue",
                "name": "Revenue & Tax Authority",
                "department": "Ministry of Finance",
                "protocol": Agency.Protocol.SOAP_ENVELOPE,
                "endpoint_url": "https://tax-soap.gov.internal/ws/TaxClearanceService",
                "api_key_secret": "secret-tax-hmac-2026",
                "avg_latency_ms": 140,
                "description": "Enterprise SOAP/WSDL gateway providing taxpayer compliance and clearance status.",
            },
            {
                "code": "health-welfare",
                "name": "Health & Social Security",
                "department": "Ministry of Health",
                "protocol": Agency.Protocol.REST_JSON,
                "endpoint_url": "https://health-api.gov.internal/v2/coverage",
                "api_key_secret": "secret-health-hmac-2026",
                "avg_latency_ms": 62,
                "description": "Modern REST/JSON microservice managing national health insurance and benefits.",
            },
            {
                "code": "transport-dmv",
                "name": "Transport & Driver Licensing",
                "department": "Ministry of Transport",
                "protocol": Agency.Protocol.LEGACY_XML,
                "endpoint_url": "https://dmv-legacy.gov.internal/feeds/driver.xml",
                "api_key_secret": "secret-dmv-hmac-2026",
                "avg_latency_ms": 115,
                "description": "Legacy XML registry tracking driver licenses and commercial endorsements.",
            },
            {
                "code": "municipal-records",
                "name": "Municipal Land & Residency",
                "department": "Department of Urban Affairs",
                "protocol": Agency.Protocol.REST_JSON,
                "endpoint_url": "https://municipal.gov.internal/api/v1/parcels",
                "api_key_secret": "secret-muni-hmac-2026",
                "avg_latency_ms": 74,
                "description": "City property, zoning, and verified address registry.",
            },
        ]

        agencies = {}
        for spec in agencies_spec:
            agency, _ = Agency.objects.update_or_create(
                code=spec["code"],
                defaults=spec,
            )
            agencies[spec["code"]] = agency

        # 2. Canonical Schemas
        schemas_spec = [
            {
                "code": "citizen_identity",
                "name": "Citizen Identity Verification",
                "version": "1.0",
                "required_fields": [
                    "national_id",
                    "full_name",
                    "date_of_birth",
                    "citizenship_status",
                    "residency_city",
                ],
                "description": "Unified legal identity contract replacing agency-specific NIN/SSN tags.",
            },
            {
                "code": "tax_clearance",
                "name": "Taxpayer Compliance & Clearance",
                "version": "1.2",
                "required_fields": [
                    "national_id",
                    "taxpayer_tin",
                    "compliance_status",
                    "filing_year",
                    "outstanding_balance",
                ],
                "description": "Canonical tax good-standing certificate normalized from SOAP responses.",
            },
            {
                "code": "health_coverage",
                "name": "National Health Coverage",
                "version": "1.0",
                "required_fields": [
                    "national_id",
                    "insurance_id",
                    "plan_tier",
                    "eligibility_status",
                    "primary_clinic",
                ],
                "description": "Unified healthcare insurance eligibility and clinic assignment.",
            },
            {
                "code": "vehicle_license",
                "name": "Driver License & Mobility Status",
                "version": "1.1",
                "required_fields": [
                    "national_id",
                    "license_number",
                    "license_class",
                    "license_status",
                    "expiry_date",
                ],
                "description": "Normalized driver credential record from Transport XML feeds.",
            },
            {
                "code": "property_residency",
                "name": "Municipal Address & Zoning",
                "version": "1.0",
                "required_fields": [
                    "national_id",
                    "parcel_id",
                    "registered_address",
                    "zoning_type",
                    "occupancy_status",
                ],
                "description": "Verified residential/commercial address and zoning status.",
            },
        ]

        schemas = {}
        for spec in schemas_spec:
            schema, _ = CanonicalSchema.objects.update_or_create(
                code=spec["code"],
                defaults=spec,
            )
            schemas[spec["code"]] = schema

        # 3. Declarative Mappings between heterogeneous agencies and canonical schemas
        mappings_spec = [
            {
                "agency": agencies["civil-registry"],
                "schema": schemas["citizen_identity"],
                "source_identifier_field": "CitizenKey.NinCode",
                "field_mappings": {
                    "national_id": "CitizenKey.NinCode",
                    "full_name": "LegalProfile.FullLegalName",
                    "date_of_birth": "LegalProfile.BirthDateISO",
                    "citizenship_status": "LegalProfile.NationalityStatus",
                    "residency_city": "Domicile.Municipality",
                },
            },
            {
                "agency": agencies["tax-revenue"],
                "schema": schemas["tax_clearance"],
                "source_identifier_field": "TaxpayerHeader.TinId",
                "field_mappings": {
                    "national_id": "TaxpayerHeader.NationalRef",
                    "taxpayer_tin": "TaxpayerHeader.TinId",
                    "compliance_status": "ComplianceBlock.ClearanceState",
                    "filing_year": "ComplianceBlock.LatestAssessmentYear",
                    "outstanding_balance": "ComplianceBlock.ArrearsAmount",
                },
            },
            {
                "agency": agencies["health-welfare"],
                "schema": schemas["health_coverage"],
                "source_identifier_field": "member_hdr.citizen_nid",
                "field_mappings": {
                    "national_id": "member_hdr.citizen_nid",
                    "insurance_id": "member_hdr.health_uid",
                    "plan_tier": "coverage.benefit_tier",
                    "eligibility_status": "coverage.active_flag",
                    "primary_clinic": "coverage.assigned_facility",
                },
            },
            {
                "agency": agencies["transport-dmv"],
                "schema": schemas["vehicle_license"],
                "source_identifier_field": "HolderRef.NationalId",
                "field_mappings": {
                    "national_id": "HolderRef.NationalId",
                    "license_number": "LicenseInfo.PermitNo",
                    "license_class": "LicenseInfo.CategoryCode",
                    "license_status": "LicenseInfo.Standing",
                    "expiry_date": "LicenseInfo.ValidUntil",
                },
            },
            {
                "agency": agencies["municipal-records"],
                "schema": schemas["property_residency"],
                "source_identifier_field": "resident.nid",
                "field_mappings": {
                    "national_id": "resident.nid",
                    "parcel_id": "parcel.cadastre_code",
                    "registered_address": "parcel.street_address",
                    "zoning_type": "parcel.land_use_zone",
                    "occupancy_status": "residency.verification_state",
                },
            },
        ]

        for m in mappings_spec:
            AgencyDatasetMapping.objects.update_or_create(
                agency=m["agency"],
                schema=m["schema"],
                defaults={
                    "source_identifier_field": m["source_identifier_field"],
                    "field_mappings": m["field_mappings"],
                    "is_active": True,
                },
            )

        # 4. Seed Demo Users & CitizenProfiles
        personas = [
            ("aarav", "Aarav Sharma", "aarav.sharma@citizen.gov.example", "NID-2026-88412", CitizenProfile.Role.CITIZEN, None, False),
            ("meera", "Meera Nair", "meera.nair@citizen.gov.example", "NID-2026-44109", CitizenProfile.Role.CITIZEN, None, False),
            ("officer_tax", "Priya Verma", "priya.verma@tax.gov.example", "OFF-TAX-104", CitizenProfile.Role.OFFICER, agencies["tax-revenue"], False),
            ("auditor", "Rohan Kulkarni", "rohan.k@audit.gov.example", "AUD-FED-009", CitizenProfile.Role.AUDITOR, None, True),
        ]

        profiles = {}
        for username, full_name, email, nid, role, agency, is_staff in personas:
            first, last = full_name.split(" ", 1)
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "first_name": first,
                    "last_name": last,
                    "email": email,
                    "is_staff": is_staff,
                    "is_superuser": is_staff,
                },
            )
            user.set_password("demo1234")
            user.first_name = first
            user.last_name = last
            user.email = email
            user.is_staff = is_staff
            user.is_superuser = is_staff
            user.save()

            profile, _ = CitizenProfile.objects.update_or_create(
                user=user,
                defaults={
                    "national_id": nid,
                    "full_name": full_name,
                    "email": email,
                    "role": role,
                    "agency": agency,
                },
            )
            profiles[username] = profile

        # 5. Seed Native Heterogenous Records (XML, SOAP, JSON) for Citizens
        citizen_datasets = [
            {
                "nid": "NID-2026-88412",
                "name": "Aarav Sharma",
                "dob": "1994-07-18",
                "city": "Bengaluru",
                "tin": "TIN-IND-992014",
                "tax_state": "CLEARED",
                "health_id": "NHP-8841-A",
                "clinic": "Indiranagar Public Health Center",
                "dl": "KA03-2019-004192",
                "parcel": "BLR-WARD88-402",
                "addr": "42 Residency Cross Rd, Bengaluru 560001",
                "zone": "MIXED_COMMERCIAL",
            },
            {
                "nid": "NID-2026-44109",
                "name": "Meera Nair",
                "dob": "1989-11-04",
                "city": "Kochi",
                "tin": "TIN-IND-557831",
                "tax_state": "CLEARED",
                "health_id": "NHP-4410-M",
                "clinic": "Ernakulam General Medical Hub",
                "dl": "KL07-2017-019384",
                "parcel": "KOC-WARD14-119",
                "addr": "18 Marine Drive Ave, Kochi 682031",
                "zone": "RESIDENTIAL",
            },
        ]

        for c in citizen_datasets:
            records = [
                (
                    agencies["civil-registry"],
                    schemas["citizen_identity"],
                    (
                        "<CivilRecord>\n"
                        f"  <CitizenKey><NinCode>{c['nid']}</NinCode></CitizenKey>\n"
                        "  <LegalProfile>\n"
                        f"    <FullLegalName>{c['name']}</FullLegalName>\n"
                        f"    <BirthDateISO>{c['dob']}</BirthDateISO>\n"
                        "    <NationalityStatus>CITIZEN_VERIFIED</NationalityStatus>\n"
                        "  </LegalProfile>\n"
                        f"  <Domicile><Municipality>{c['city']}</Municipality></Domicile>\n"
                        "</CivilRecord>"
                    ),
                ),
                (
                    agencies["tax-revenue"],
                    schemas["tax_clearance"],
                    (
                        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
                        'xmlns:tax="http://tax.gov.internal/ws">\n'
                        "  <soapenv:Body>\n"
                        "    <tax:TaxClearanceResponse>\n"
                        "      <tax:TaxpayerHeader>\n"
                        f"        <tax:NationalRef>{c['nid']}</tax:NationalRef>\n"
                        f"        <tax:TinId>{c['tin']}</tax:TinId>\n"
                        "      </tax:TaxpayerHeader>\n"
                        "      <tax:ComplianceBlock>\n"
                        f"        <tax:ClearanceState>{c['tax_state']}</tax:ClearanceState>\n"
                        "        <tax:LatestAssessmentYear>2026</tax:LatestAssessmentYear>\n"
                        "        <tax:ArrearsAmount>0.00</tax:ArrearsAmount>\n"
                        "      </tax:ComplianceBlock>\n"
                        "    </tax:TaxClearanceResponse>\n"
                        "  </soapenv:Body>\n"
                        "</soapenv:Envelope>"
                    ),
                ),
                (
                    agencies["health-welfare"],
                    schemas["health_coverage"],
                    json.dumps(
                        {
                            "member_hdr": {
                                "citizen_nid": c["nid"],
                                "health_uid": c["health_id"],
                            },
                            "coverage": {
                                "benefit_tier": "UNIVERSAL_PLUS",
                                "active_flag": "ELIGIBLE_ACTIVE",
                                "assigned_facility": c["clinic"],
                            },
                        },
                        indent=2,
                    ),
                ),
                (
                    agencies["transport-dmv"],
                    schemas["vehicle_license"],
                    (
                        "<DriverMaster>\n"
                        f"  <HolderRef><NationalId>{c['nid']}</NationalId></HolderRef>\n"
                        "  <LicenseInfo>\n"
                        f"    <PermitNo>{c['dl']}</PermitNo>\n"
                        "    <CategoryCode>LMV-NON-TRANSPORT</CategoryCode>\n"
                        "    <Standing>VALID_GOOD_STANDING</Standing>\n"
                        "    <ValidUntil>2031-08-30</ValidUntil>\n"
                        "  </LicenseInfo>\n"
                        "</DriverMaster>"
                    ),
                ),
                (
                    agencies["municipal-records"],
                    schemas["property_residency"],
                    json.dumps(
                        {
                            "resident": {"nid": c["nid"]},
                            "parcel": {
                                "cadastre_code": c["parcel"],
                                "street_address": c["addr"],
                                "land_use_zone": c["zone"],
                            },
                            "residency": {"verification_state": "VERIFIED_OCCUPANT"},
                        },
                        indent=2,
                    ),
                ),
            ]

            for agency, schema, raw in records:
                AgencyCitizenRecord.objects.update_or_create(
                    agency=agency,
                    schema=schema,
                    national_id=c["nid"],
                    defaults={"raw_payload": raw},
                )

        # 6. Unified Multi-Agency Government Services
        services_spec = [
            {
                "code": "small-business-bundle",
                "name": "Small Business Permit & Tax Clearance Bundle",
                "category": GovernmentService.Category.BUSINESS,
                "lead_agency": agencies["municipal-records"],
                "sla_hours": 12,
                "traditional_steps_count": 6,
                "description": (
                    "Combines identity check, taxpayer good-standing verification, and municipal "
                    "commercial zoning confirmation into one Once-Only submission."
                ),
                "required_verifications": [
                    {
                        "agency_code": "civil-registry",
                        "schema_code": "citizen_identity",
                        "step_title": "Verify Founder Legal Identity (Legacy XML)",
                    },
                    {
                        "agency_code": "tax-revenue",
                        "schema_code": "tax_clearance",
                        "step_title": "Verify Tax Clearance Certificate (SOAP)",
                    },
                    {
                        "agency_code": "municipal-records",
                        "schema_code": "property_residency",
                        "step_title": "Verify Commercial Premises Zoning (REST/JSON)",
                    },
                ],
            },
            {
                "code": "family-health-enrollment",
                "name": "Family & Citizen Healthcare Benefit Enrollment",
                "category": GovernmentService.Category.FAMILY_HEALTH,
                "lead_agency": agencies["health-welfare"],
                "sla_hours": 6,
                "traditional_steps_count": 4,
                "description": (
                    "Enrolls citizens into universal healthcare benefits by orchestrating Civil "
                    "Registry identity, Municipal domicile, and Health eligibility records."
                ),
                "required_verifications": [
                    {
                        "agency_code": "civil-registry",
                        "schema_code": "citizen_identity",
                        "step_title": "Confirm Civil Identity & Birth Record",
                    },
                    {
                        "agency_code": "municipal-records",
                        "schema_code": "property_residency",
                        "step_title": "Confirm Local Domicile Address",
                    },
                    {
                        "agency_code": "health-welfare",
                        "schema_code": "health_coverage",
                        "step_title": "Activate Health Plan Coverage",
                    },
                ],
            },
            {
                "code": "mobility-license-renewal",
                "name": "Driver License & Compliance Renewal",
                "category": GovernmentService.Category.TRANSPORT,
                "lead_agency": agencies["transport-dmv"],
                "sla_hours": 4,
                "traditional_steps_count": 5,
                "description": (
                    "Automatically validates identity, driver standing, and tax clearance before "
                    "issuing a renewed digital driver license."
                ),
                "required_verifications": [
                    {
                        "agency_code": "civil-registry",
                        "schema_code": "citizen_identity",
                        "step_title": "Validate National Identity",
                    },
                    {
                        "agency_code": "transport-dmv",
                        "schema_code": "vehicle_license",
                        "step_title": "Inspect Driver License Standing (XML)",
                    },
                    {
                        "agency_code": "tax-revenue",
                        "schema_code": "tax_clearance",
                        "step_title": "Check Motor/Tax Arrears (SOAP)",
                    },
                ],
            },
            {
                "code": "housing-utility-subsidy",
                "name": "Affordable Housing & Utility Relief Grant",
                "category": GovernmentService.Category.HOUSING,
                "lead_agency": agencies["municipal-records"],
                "sla_hours": 24,
                "traditional_steps_count": 7,
                "description": (
                    "Eliminates seven paper affidavits by verifying residency, tax bracket, "
                    "identity, and health vulnerability status across four agencies."
                ),
                "required_verifications": [
                    {
                        "agency_code": "civil-registry",
                        "schema_code": "citizen_identity",
                        "step_title": "Verify Applicant Identity",
                    },
                    {
                        "agency_code": "tax-revenue",
                        "schema_code": "tax_clearance",
                        "step_title": "Verify Tax Filing & Standing",
                    },
                    {
                        "agency_code": "municipal-records",
                        "schema_code": "property_residency",
                        "step_title": "Verify Registered Residency Parcel",
                    },
                    {
                        "agency_code": "health-welfare",
                        "schema_code": "health_coverage",
                        "step_title": "Verify Social & Health Benefit Tier",
                    },
                ],
            },
        ]

        services = {}
        for spec in services_spec:
            svc, _ = GovernmentService.objects.update_or_create(
                code=spec["code"],
                defaults=spec,
            )
            services[spec["code"]] = svc

        # 7. Seed sample applications & audit history only if none exist yet
        if not ServiceApplication.objects.exists():
            app1 = create_service_application(
                citizen=profiles["aarav"],
                service=services["small-business-bundle"],
                applicant_notes="Initial Once-Only application for SaaS consultancy registration.",
            )
            grant_bundle_consents(app1)
            orchestrate_application(app1, correlation_id="seed-orch-001")

            # Draft application for Meera without consents yet so reviewers can test CONSENT_PENDING
            app2 = create_service_application(
                citizen=profiles["meera"],
                service=services["mobility-license-renewal"],
                applicant_notes="Awaiting consent demonstration.",
            )
            orchestrate_application(app2, correlation_id="seed-orch-002")

        self.stdout.write(
            self.style.SUCCESS(
                "GovBridge seeded successfully! Demo login password for all personas: demo1234"
            )
        )
