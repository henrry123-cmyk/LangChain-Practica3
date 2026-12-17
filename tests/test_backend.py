from contextlib import asynccontextmanager
import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["GOOGLE_API_KEY"] = "test-google-key"
os.environ["SUPABASE_DB_URL"] = "postgresql+psycopg://user:password@127.0.0.1:5432/recipes"
os.environ["APP_SECRET_KEY"] = "test-only-secret-key-with-at-least-thirty-two-characters"

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from agno.vectordb.pgvector import PgVector

with patch.object(PgVector, "exists", return_value=True):
    import agente


class BackendApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_engine = agente.database_engine
        self.previous_schema_ready = agente._schema_ready
        agente.database_engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        agente._schema_ready = False
        self.client = TestClient(agente.app)

    def tearDown(self) -> None:
        agente.database_engine.dispose()
        agente.database_engine = self.previous_engine
        agente._schema_ready = self.previous_schema_ready

    def register_and_get_token(self) -> tuple[str, str]:
        response = self.client.post(
            "/api/auth/register",
            json={"email": "cook@example.com", "password": "a-strong-password"},
        )
        self.assertEqual(response.status_code, 201)
        body = response.json()
        return body["access_token"], body["user"]["id"]

    def test_registration_login_and_me(self) -> None:
        token, user_id = self.register_and_get_token()
        login = self.client.post(
            "/api/auth/login",
            json={"email": "COOK@example.com", "password": "a-strong-password"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json()["user"]["id"], user_id)

        current = self.client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json(), {"id": user_id, "email": "cook@example.com"})

    def test_duplicate_registration_and_invalid_password_are_rejected(self) -> None:
        self.register_and_get_token()
        duplicate = self.client.post(
            "/api/auth/register",
            json={"email": "cook@example.com", "password": "another-strong-password"},
        )
        self.assertEqual(duplicate.status_code, 409)

        invalid = self.client.post(
            "/api/auth/register",
            json={"email": "not-an-email", "password": "short"},
        )
        self.assertEqual(invalid.status_code, 422)

    def test_agentos_rejects_cross_user_session_and_run_requests(self) -> None:
        token, _ = self.register_and_get_token()
        headers = {"Authorization": f"Bearer {token}"}

        sessions = self.client.get("/sessions?user_id=another-user", headers=headers)
        run = self.client.post(
            "/agents/chef-personal-ia/runs",
            headers=headers,
            data={"message": "Dame una receta", "user_id": "another-user"},
        )
        run_history = self.client.get(
            "/agents/chef-personal-ia/runs?session_id=someone-else",
            headers=headers,
        )

        self.assertEqual(sessions.status_code, 403)
        self.assertEqual(run.status_code, 403)
        self.assertEqual(run_history.status_code, 404)

    def test_cors_allows_vite_frontend_preflight(self) -> None:
        response = self.client.options(
            "/api/auth/login",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"],
            "http://localhost:5173",
        )

    def test_pdf_upload_is_validated_and_listed_for_its_owner(self) -> None:
        token, user_id = self.register_and_get_token()
        headers = {"Authorization": f"Bearer {token}"}
        pdf_path = Path(__file__).resolve().parents[1] / "docs" / "recetas.pdf"

        with patch.object(agente.base_conocimiento, "insert") as index_pdf:
            with pdf_path.open("rb") as pdf_file:
                uploaded = self.client.post(
                    "/api/documents/upload",
                    headers=headers,
                    files={"file": ("recetas.pdf", pdf_file, "application/pdf")},
                )

        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        self.assertEqual(uploaded.json()["filename"], "recetas.pdf")
        index_pdf.assert_called_once()
        self.assertEqual(index_pdf.call_args.kwargs["user_id"], user_id)

        documents = self.client.get("/api/documents", headers=headers)
        self.assertEqual(documents.status_code, 200)
        self.assertEqual(documents.json()["documents"][0]["filename"], "recetas.pdf")

        other_user_response = self.client.post(
            "/api/auth/register",
            json={"email": "other@example.com", "password": "another-strong-password"},
        )
        other_user_token = other_user_response.json()["access_token"]
        other_documents = self.client.get(
            "/api/documents",
            headers={"Authorization": f"Bearer {other_user_token}"},
        )
        self.assertEqual(other_documents.status_code, 200)
        self.assertEqual(other_documents.json()["documents"], [])

    def test_upload_rejects_non_pdf_content(self) -> None:
        token, _ = self.register_and_get_token()
        response = self.client.post(
            "/api/documents/upload",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("not-a-pdf.pdf", b"not a PDF", "application/pdf")},
        )
        self.assertEqual(response.status_code, 400)

    def test_application_lifespan_indexes_shared_recipe_pdfs(self) -> None:
        @asynccontextmanager
        async def no_external_database_startup(_):
            yield

        with (
            patch.object(agente, "agent_os_lifespan", no_external_database_startup),
            patch.object(agente.base_conocimiento, "insert") as index_pdf,
            TestClient(agente.app) as client,
        ):
            response = client.get("/docs")

        self.assertEqual(response.status_code, 200)
        index_pdf.assert_called_once()
        self.assertEqual(index_pdf.call_args.kwargs["name"], "recetas.pdf")
        self.assertEqual(index_pdf.call_args.kwargs["skip_if_exists"], True)
