from contextlib import asynccontextmanager
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, patch

os.environ["GOOGLE_API_KEY"] = "test-google-key"
os.environ["SUPABASE_DB_URL"] = "postgresql+psycopg://user:password@127.0.0.1:5432/recipes"
os.environ["APP_SECRET_KEY"] = "test-only-secret-key-with-at-least-thirty-two-characters"

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

import agente


class FakeAgent:
    def __init__(self) -> None:
        self.threads: dict[str, list[object]] = {}

    def invoke(self, request: dict, config: dict) -> dict:
        thread_id = config["configurable"]["thread_id"]
        messages = self.threads.setdefault(thread_id, [])
        human_message = HumanMessage(content=request["messages"][-1]["content"])
        messages.extend(
            [
                human_message,
                ToolMessage(
                    content=json.dumps(
                        {
                            "results": [
                                {
                                    "source": "recetas.pdf",
                                    "page": "2",
                                    "content": "Cocina a fuego lento.",
                                }
                            ]
                        }
                    ),
                    name="buscar_en_recetarios",
                    tool_call_id=f"call-{len(messages)}",
                ),
                AIMessage(content=f"Receta consultada: {human_message.content}"),
            ]
        )
        return {"messages": messages}

    def get_state(self, config: dict) -> SimpleNamespace:
        thread_id = config["configurable"]["thread_id"]
        return SimpleNamespace(values={"messages": self.threads.get(thread_id, [])})


class FakeCheckpointer:
    def __init__(self) -> None:
        self.deleted_threads: list[str] = []

    def delete_thread(self, thread_id: str) -> None:
        self.deleted_threads.append(thread_id)
        fake_agent.threads.pop(thread_id, None)


fake_agent = FakeAgent()


class BackendApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_engine = agente.database_engine
        self.previous_checkpointer = agente.checkpointer
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        agente.database_engine = self.engine
        agente.database_metadata.create_all(self.engine)
        agente.checkpointer = FakeCheckpointer()
        fake_agent.threads.clear()
        self.client = TestClient(agente.app)

    def tearDown(self) -> None:
        self.client.close()
        self.engine.dispose()
        agente.database_engine = self.previous_engine
        agente.checkpointer = self.previous_checkpointer

    def register_and_get_token(self, email: str = "cook@example.com") -> tuple[str, str]:
        response = self.client.post(
            "/api/auth/register",
            json={"email": email, "password": "a-strong-password"},
        )
        self.assertEqual(response.status_code, 201, response.text)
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

    def test_conversations_are_private_and_can_be_renamed_and_deleted(self) -> None:
        owner_token, _ = self.register_and_get_token()
        other_token, _ = self.register_and_get_token("other@example.com")
        owner_headers = {"Authorization": f"Bearer {owner_token}"}
        other_headers = {"Authorization": f"Bearer {other_token}"}

        created = self.client.post(
            "/api/conversations",
            headers=owner_headers,
            json={"name": "Recetas familiares"},
        )
        self.assertEqual(created.status_code, 201)
        thread_id = created.json()["thread_id"]

        owner_list = self.client.get("/api/conversations", headers=owner_headers)
        other_list = self.client.get("/api/conversations", headers=other_headers)
        self.assertEqual(len(owner_list.json()["conversations"]), 1)
        self.assertEqual(other_list.json()["conversations"], [])
        self.assertEqual(
            self.client.patch(
                f"/api/conversations/{thread_id}",
                headers=other_headers,
                json={"name": "No autorizado"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/conversations/{thread_id}",
                headers=other_headers,
            ).status_code,
            404,
        )

        renamed = self.client.patch(
            f"/api/conversations/{thread_id}",
            headers=owner_headers,
            json={"name": "Postres"},
        )
        self.assertEqual(renamed.json()["name"], "Postres")
        deleted = self.client.delete(
            f"/api/conversations/{thread_id}",
            headers=owner_headers,
        )
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(fake_agent.threads, {})

    def test_chat_cites_rag_source_and_restores_thread_history(self) -> None:
        token, _ = self.register_and_get_token()
        headers = {"Authorization": f"Bearer {token}"}
        created = self.client.post("/api/conversations", headers=headers, json={})
        thread_id = created.json()["thread_id"]

        with patch.object(agente, "make_agent", return_value=fake_agent):
            first = self.client.post(
                "/api/chat",
                headers=headers,
                json={"thread_id": thread_id, "message": "Dame una sopa"},
            )
            second = self.client.post(
                "/api/chat",
                headers=headers,
                json={"thread_id": thread_id, "message": "¿Cuánto tiempo la cocino?"},
            )
            history = self.client.get(
                f"/api/conversations/{thread_id}/messages",
                headers=headers,
            )

        self.assertEqual(first.status_code, 200, first.text)
        self.assertIn("Fuente: recetas.pdf", first.json()["answer"])
        self.assertEqual(first.json()["sources"][0]["name"], "recetas.pdf, página 2")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(
            [message["role"] for message in history.json()["messages"]],
            ["user", "assistant", "user", "assistant"],
        )
        self.assertEqual(
            history.json()["messages"][0]["content"],
            "Dame una sopa",
        )
        self.assertEqual(
            history.json()["messages"][1]["sources"][0]["name"],
            "recetas.pdf, página 2",
        )

    def test_upload_indexes_pdf_and_lists_it_only_for_owner(self) -> None:
        token, user_id = self.register_and_get_token()
        headers = {"Authorization": f"Bearer {token}"}
        pdf_path = Path(__file__).resolve().parents[1] / "docs" / "recetas.pdf"

        with patch.object(agente, "index_pdf") as index_pdf:
            with pdf_path.open("rb") as pdf_file:
                uploaded = self.client.post(
                    "/api/documents/upload",
                    headers=headers,
                    files={"file": ("recetas.pdf", pdf_file, "application/pdf")},
                )

        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        self.assertEqual(uploaded.json()["filename"], "recetas.pdf")
        index_pdf.assert_called_once_with(ANY, "recetas.pdf", ANY, user_id)

        documents = self.client.get("/api/documents", headers=headers)
        self.assertEqual(documents.status_code, 200)
        self.assertEqual(documents.json()["documents"][0]["filename"], "recetas.pdf")

        other_token, _ = self.register_and_get_token("other@example.com")
        other_documents = self.client.get(
            "/api/documents",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        self.assertEqual(other_documents.json()["documents"], [])

    def test_upload_rejects_non_pdf_content(self) -> None:
        token, _ = self.register_and_get_token()
        response = self.client.post(
            "/api/documents/upload",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("not-a-pdf.pdf", b"not a PDF", "application/pdf")},
        )
        self.assertEqual(response.status_code, 400)

    def test_pdf_text_is_split_with_page_metadata(self) -> None:
        pdf_path = Path(__file__).resolve().parents[1] / "docs" / "recetas.pdf"
        chunks = agente.document_chunks(pdf_path)

        self.assertTrue(chunks)
        self.assertTrue(all(len(chunk.page_content) <= agente.CHUNK_SIZE for chunk in chunks))
        self.assertTrue(all(chunk.metadata.get("page") for chunk in chunks))

    def test_rag_tool_returns_exact_source_and_page(self) -> None:
        with patch.object(
            agente,
            "search_user_recipes",
            return_value=[
                {"source": "recetario.pdf", "page": "3", "content": "Salsa de tomate"}
            ],
        ):
            result = json.loads(agente.build_tools("owner-id")[0].invoke({"query": "salsa"}))
        self.assertEqual(result["results"][0]["source"], "recetario.pdf")
        self.assertEqual(result["results"][0]["page"], "3")

    def test_rag_search_scopes_results_to_shared_and_current_user_documents(self) -> None:
        class FakeResult:
            def mappings(self) -> list[dict[str, str]]:
                return [
                    {
                        "source": "recetario.pdf",
                        "page": "1",
                        "content": "Receta privada",
                    }
                ]

        class FakeConnection:
            statement = ""
            parameters: dict[str, str] = {}

            def __enter__(self) -> "FakeConnection":
                return self

            def __exit__(self, *args: object) -> None:
                del args
                return None

            def execute(self, statement: object, parameters: dict[str, str]) -> FakeResult:
                self.statement = str(statement)
                self.parameters = parameters
                return FakeResult()

        connection = FakeConnection()

        class FakeEngine:
            def connect(self) -> FakeConnection:
                return connection

        with (
            patch.object(agente, "embeddings") as embedder,
            patch.object(agente, "database_engine", FakeEngine()),
        ):
            embedder.embed_query.return_value = [0.0] * agente.EMBEDDING_DIMENSIONS
            results = agente.search_user_recipes("receta", "owner-id")

        self.assertIn("COALESCE(user_id, meta_data->>'user_id')", connection.statement)
        self.assertEqual(connection.parameters["user_id"], "owner-id")
        self.assertEqual(results[0]["content"], "Receta privada")

    def test_duckduckgo_tool_returns_titles_and_urls(self) -> None:
        class FakeDDGS:
            def text(self, query: str, max_results: int) -> list[dict[str, str]]:
                self.query = query
                self.max_results = max_results
                return [{"title": "Sustituciones", "href": "https://example.test", "body": "Ideas"}]

        with patch.object(agente, "DDGS", FakeDDGS):
            result = json.loads(agente.build_tools("owner-id")[1].invoke({"query": "sustitución"}))
        self.assertEqual(result["results"][0]["title"], "Sustituciones")
        self.assertEqual(result["results"][0]["url"], "https://example.test")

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

    def test_health_and_swagger_routes_are_registered(self) -> None:
        with patch.object(agente, "ensure_application_tables"):
            health = self.client.get("/api/health")
            docs = self.client.get("/docs")

        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok"})
        self.assertEqual(docs.status_code, 200)

    def test_lifespan_initializes_and_closes_postgres_saver(self) -> None:
        class FakePool:
            def __init__(self, **kwargs: object) -> None:
                self.opened = False
                self.closed = False
                self.options = kwargs

            def open(self, wait: bool = False) -> None:
                self.opened = wait

            def close(self) -> None:
                self.closed = True

        class FakeSaver:
            def __init__(self, pool: FakePool) -> None:
                self.pool = pool
                self.initialized = False

            def setup(self) -> None:
                self.initialized = True

        pool: FakePool | None = None

        def create_pool(**kwargs: object) -> FakePool:
            nonlocal pool
            pool = FakePool(**kwargs)
            return pool

        @asynccontextmanager
        async def lifespan():
            with (
                patch.object(agente, "ensure_application_tables"),
                patch.object(agente, "ConnectionPool", side_effect=create_pool),
                patch.object(agente, "PostgresSaver", FakeSaver),
                patch.object(agente, "index_pdf"),
            ):
                async with agente.application_lifespan(agente.app):
                    self.assertIsInstance(agente.checkpointer, FakeSaver)
                    yield

        import asyncio

        asyncio.run(self._assert_lifespan(lifespan, lambda: pool))

    async def _assert_lifespan(self, lifespan: object, get_pool: object) -> None:
        async with lifespan():
            self.assertTrue(get_pool().opened)
        self.assertTrue(get_pool().closed)
        self.assertIsNone(agente.checkpointer)
        self.assertIsNone(agente.checkpointer_pool)


if __name__ == "__main__":
    unittest.main()
