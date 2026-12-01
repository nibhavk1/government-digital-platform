import json

from django.contrib.auth.models import User
from django.test import TestCase

from exchange.bus import execute_interoperable_fetch, verify_audit_chain
from exchange.models import CitizenProfile, ConsentGrant, DataExchangeLog
from registry.models import (
    Agency,
    AgencyCitizenRecord,
    AgencyDatasetMapping,
    CanonicalSchema,
)


class ExchangeBusAndLedgerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="citizen1", password="pw")
        self.citizen = CitizenProfile.objects.create(
            user=self.user,
            national_id="NID-EX-01",
            full_name="Test Citizen",
            email="citizen@example.gov",
        )
        self.agency = Agency.objects.create(
            code="tax-auth",
            name="Tax Auth",
            department="Finance",
            protocol=Agency.Protocol.REST_JSON,
            endpoint_url="https://tax.internal/api",
            api_key_secret="super-secret-key",
        )
        self.schema = CanonicalSchema.objects.create(
            code="tax_clearance",
            name="Tax Clearance",
            required_fields=["national_id", "compliance_status"],
        )
        AgencyDatasetMapping.objects.create(
            agency=self.agency,
            schema=self.schema,
            source_identifier_field="nid",
            field_mappings={
                "national_id": "nid",
                "compliance_status": "status",
            },
        )
        AgencyCitizenRecord.objects.create(
            agency=self.agency,
            schema=self.schema,
            national_id="NID-EX-01",
            raw_payload=json.dumps({"nid": "NID-EX-01", "status": "CLEARED"}),
        )

    def test_consent_gate_revocation_and_hash_chain_tamper_detection(self):
        # 1. Without consent -> denied and logged
        denied = execute_interoperable_fetch(
            citizen=self.citizen,
            provider_agency=self.agency,
            schema=self.schema,
            purpose="Test without consent",
        )
        self.assertFalse(denied.success)
        self.assertEqual(denied.status, DataExchangeLog.Status.DENIED_NO_CONSENT)

        # 2. Grant consent -> succeeds
        grant = ConsentGrant.objects.create(
            citizen=self.citizen,
            provider_agency=self.agency,
            schema=self.schema,
            purpose="Tax Check",
        )
        ok = execute_interoperable_fetch(
            citizen=self.citizen,
            provider_agency=self.agency,
            schema=self.schema,
            purpose="Test with consent",
        )
        self.assertTrue(ok.success)
        self.assertEqual(ok.canonical_payload["compliance_status"], "CLEARED")

        # 3. Revoke consent -> subsequent fetch is blocked
        grant.revoke()
        revoked = execute_interoperable_fetch(
            citizen=self.citizen,
            provider_agency=self.agency,
            schema=self.schema,
            purpose="Test after revoke",
        )
        self.assertFalse(revoked.success)
        self.assertEqual(revoked.status, DataExchangeLog.Status.DENIED_NO_CONSENT)

        # 4. Hash chain should be valid across all 3 entries
        check = verify_audit_chain()
        self.assertTrue(check["valid"])
        self.assertEqual(check["total_checked"], 3)

        # 5. Tamper with log #2 payload directly in DB -> chain verification catches it
        DataExchangeLog.objects.filter(sequence_number=2).update(
            canonical_payload_snapshot={"compliance_status": "TAMPERED"}
        )
        tamper_check = verify_audit_chain()
        self.assertFalse(tamper_check["valid"])
        self.assertEqual(tamper_check["broken_sequence"], 2)
