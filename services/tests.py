import json

from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from exchange.models import CitizenProfile
from registry.models import Agency
from services.models import GovernmentService, ServiceApplication, VerificationStep
from services.orchestrator import (
    create_service_application,
    grant_bundle_consents,
    orchestrate_application,
)


class OrchestrationAndApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_govbridge")

    def test_end_to_end_orchestration_with_outage_and_recovery(self):
        meera = CitizenProfile.objects.get(national_id="NID-2026-44109")
        service = GovernmentService.objects.get(code="family-health-enrollment")

        app = create_service_application(citizen=meera, service=service)
        self.assertEqual(app.status, ServiceApplication.Status.CONSENT_PENDING)

        # Take health agency offline before orchestrating
        health = Agency.objects.get(code="health-welfare")
        health.health_status = Agency.HealthStatus.OFFLINE
        health.save()

        grant_bundle_consents(app)
        orchestrate_application(app)
        app.refresh_from_db()
        self.assertEqual(app.status, ServiceApplication.Status.ACTION_REQUIRED)
        self.assertTrue(
            app.steps.filter(
                agency=health, status=VerificationStep.Status.RETRY_QUEUED
            ).exists()
        )

        # Restore agency and retry orchestration -> APPROVED
        health.health_status = Agency.HealthStatus.HEALTHY
        health.save()
        orchestrate_application(app)
        app.refresh_from_db()
        self.assertEqual(app.status, ServiceApplication.Status.APPROVED)
        self.assertIn("health_coverage", app.consolidated_data)

    def test_portal_pages_and_rest_api_endpoints(self):
        client = Client()

        # Consolidated portal pages return 200
        for name in ("home", "citizen_portal", "interop_console"):
            resp = client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, msg=f"Failed on {name}")
            self.assertIn("X-Correlation-ID", resp.headers)

        # API health, agencies, audit verify, openapi
        self.assertEqual(client.get(reverse("api_health")).status_code, 200)
        self.assertEqual(client.get(reverse("api_agencies")).status_code, 200)
        audit_resp = client.get(reverse("api_audit_verify"))
        self.assertEqual(audit_resp.status_code, 200)
        self.assertTrue(audit_resp.json()["valid"])

        openapi_resp = client.get(reverse("api_openapi"))
        self.assertEqual(openapi_resp.status_code, 200)
        self.assertEqual(openapi_resp.json()["openapi"], "3.0.3")

        # Live API query for Aarav (consented for tax-revenue during seed)
        query_resp = client.post(
            reverse("api_exchange_query"),
            data=json.dumps(
                {
                    "national_id": "NID-2026-88412",
                    "agency_code": "tax-revenue",
                    "schema_code": "tax_clearance",
                    "purpose": "Automated API Test",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(query_resp.status_code, 200)
        data = query_resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["canonical_payload"]["compliance_status"], "CLEARED")
