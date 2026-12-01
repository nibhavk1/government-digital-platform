import json

from django.test import TestCase

from registry.adapters import (
    AdapterError,
    AgencyUnavailableError,
    normalize_to_canonical,
    parse_raw_payload,
    simulate_agency_fetch,
)
from registry.models import (
    Agency,
    AgencyCitizenRecord,
    AgencyDatasetMapping,
    CanonicalSchema,
)


class AdapterNormalizationTests(TestCase):
    def setUp(self):
        self.schema = CanonicalSchema.objects.create(
            code="citizen_identity",
            name="Citizen Identity",
            version="1.0",
            required_fields=["national_id", "full_name", "date_of_birth"],
        )

    def test_legacy_xml_normalization(self):
        agency = Agency.objects.create(
            code="civil-xml",
            name="Civil XML",
            department="Interior",
            protocol=Agency.Protocol.LEGACY_XML,
            endpoint_url="https://civil.internal/xml",
            api_key_secret="sec-xml",
        )
        mapping = AgencyDatasetMapping.objects.create(
            agency=agency,
            schema=self.schema,
            source_identifier_field="Ids.Nin",
            field_mappings={
                "national_id": "Ids.Nin",
                "full_name": "Person.LegalName",
                "date_of_birth": "Person.Dob",
            },
        )
        raw_xml = (
            "<Record><Ids><Nin>NID-100</Nin></Ids>"
            "<Person><LegalName>Anita Rao</LegalName><Dob>1992-01-15</Dob></Person></Record>"
        )
        canonical = normalize_to_canonical(raw_xml, mapping)
        self.assertEqual(canonical["national_id"], "NID-100")
        self.assertEqual(canonical["full_name"], "Anita Rao")
        self.assertEqual(canonical["date_of_birth"], "1992-01-15")
        self.assertEqual(canonical["_adapter_meta"]["completeness_pct"], 100)

    def test_soap_envelope_unwrapping_and_normalization(self):
        agency = Agency.objects.create(
            code="tax-soap",
            name="Tax SOAP",
            department="Finance",
            protocol=Agency.Protocol.SOAP_ENVELOPE,
            endpoint_url="https://tax.internal/soap",
            api_key_secret="sec-soap",
        )
        mapping = AgencyDatasetMapping.objects.create(
            agency=agency,
            schema=self.schema,
            source_identifier_field="Header.Ref",
            field_mappings={
                "national_id": "Header.Ref",
                "full_name": "Taxpayer.Name",
                "date_of_birth": "Taxpayer.Dob",
            },
        )
        raw_soap = (
            '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:ns="http://tax.internal/ns">'
            "<soapenv:Body><ns:Resp>"
            "<ns:Header><ns:Ref>NID-200</ns:Ref></ns:Header>"
            "<ns:Taxpayer><ns:Name>Vikram Sen</ns:Name><ns:Dob>1988-05-20</ns:Dob></ns:Taxpayer>"
            "</ns:Resp></soapenv:Body></soapenv:Envelope>"
        )
        canonical = normalize_to_canonical(raw_soap, mapping)
        self.assertEqual(canonical["national_id"], "NID-200")
        self.assertEqual(canonical["full_name"], "Vikram Sen")
        self.assertEqual(canonical["_adapter_meta"]["missing_required_fields"], [])

    def test_rest_json_and_circuit_breaker_offline(self):
        agency = Agency.objects.create(
            code="health-json",
            name="Health JSON",
            department="Health",
            protocol=Agency.Protocol.REST_JSON,
            endpoint_url="https://health.internal/api",
            api_key_secret="sec-json",
            health_status=Agency.HealthStatus.HEALTHY,
        )
        mapping = AgencyDatasetMapping.objects.create(
            agency=agency,
            schema=self.schema,
            source_identifier_field="nid",
            field_mappings={
                "national_id": "nid",
                "full_name": "profile.name",
                "date_of_birth": "profile.dob",
            },
        )
        AgencyCitizenRecord.objects.create(
            agency=agency,
            schema=self.schema,
            national_id="NID-300",
            raw_payload=json.dumps({"nid": "NID-300", "profile": {"name": "Kiran", "dob": "1995-03-09"}}),
        )

        _, canonical, _ = simulate_agency_fetch(agency, self.schema, "NID-300")
        self.assertEqual(canonical["full_name"], "Kiran")

        agency.health_status = Agency.HealthStatus.OFFLINE
        agency.save()
        with self.assertRaises(AgencyUnavailableError):
            simulate_agency_fetch(agency, self.schema, "NID-300")

        with self.assertRaises(AdapterError):
            parse_raw_payload("{bad-json", Agency.Protocol.REST_JSON)
