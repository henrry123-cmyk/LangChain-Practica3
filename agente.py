import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlencode
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    MetaData,
    String,
    Table,
    create_engine,
    desc,
    func,
    insert,
    select,
)
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request as StarletteRequest
from starlette.types import ASGIApp, Receive, Scope, Send
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.knowledge.chunking.recursive import RecursiveChunking
from agno.knowledge.embedder.google import GeminiEmbedder
from agno.knowledge.knowledge import Knowledge
from agno.knowledge.reader.pdf_reader import PDFReader
from agno.models.google import Gemini
from agno.os import AgentOS
from agno.tools.duckduckgo import DuckDuckGoTools
from agno.vectordb.pgvector import PgVector
from agno.vectordb.search import SearchType


ROOT_DIR = Path(__file__).resolve().parent
DOCS_DIR = ROOT_DIR / "docs"
MAX_PDF_SIZE = 25 * 1024 * 1024
MAX_AGENT_REQUEST_SIZE = 2 * 1024 * 1024
TOKEN_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
ALLOWED_ORIGINS = ["http://localhost:5173", "http://localhost:3000"]

load_dotenv(ROOT_DIR / ".env")

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "").strip()
SUPABASE_DB_URL = os.getenv("SUPABASE_DB_URL", "").strip()
APP_SECRET_KEY = os.getenv("APP_SECRET_KEY", "").strip()

if not GOOGLE_API_KEY or GOOGLE_API_KEY == "TU_API_KEY_AQUI":
    raise RuntimeError("Configura una GOOGLE_API_KEY válida en el archivo .env.")
if not SUPABASE_DB_URL.startswith("postgresql+psycopg://"):
    raise RuntimeError(
        "Configura SUPABASE_DB_URL con el formato "
        "postgresql+psycopg://postgres.[ID]:[PASSWORD]@... en .env."
    )
if any(value in SUPABASE_DB_URL for value in ("[ID]", "[PASSWORD]", "[REGION]")):
    raise RuntimeError("Reemplaza los marcadores de SUPABASE_DB_URL en .env.")
if len(APP_SECRET_KEY) < 32 or APP_SECRET_KEY.startswith(("REPLACE_", "REEMPLAZA_", "CHANGE_ME")):
    raise RuntimeError(
        "Configura APP_SECRET_KEY en .env con una clave aleatoria de al menos 32 caracteres."
    )


token_serializer = URLSafeTimedSerializer(APP_SECRET_KEY, salt="chef-personal-auth-v1")
database_engine = create_engine(SUPABASE_DB_URL, pool_pre_ping=True)
postgres_db = PostgresDb(db_url=SUPABASE_DB_URL)

database_metadata = MetaData()
users_table = Table(
    "chef_users",
    database_metadata,
    Column("user_id", String(36), primary_key=True),
    Column("email", String(254), nullable=False, unique=True, index=True),
    Column("password_salt", String(32), nullable=False),
    Column("password_hash", String(64), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
documents_table = Table(
    "chef_uploaded_documents",
    database_metadata,
    Column("document_id", String(36), primary_key=True),
    Column(
        "user_id",
        String(36),
        ForeignKey("chef_users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("filename", String(255), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

_schema_lock = threading.Lock()
_schema_ready = False


def ensure_application_tables() -> None:
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if not _schema_ready:
            database_metadata.create_all(database_engine)
            _schema_ready = True


def create_pdf_reader() -> PDFReader:
    return PDFReader(chunking_strategy=RecursiveChunking(chunk_size=1000, overlap=200))


vector_db = PgVector(
    table_name="documentos_recetas",
    db_url=SUPABASE_DB_URL,
    embedder=GeminiEmbedder(id="gemini-embedding-001", api_key=GOOGLE_API_KEY),
    search_type=SearchType.hybrid,
    content_language="simple",
)

base_conocimiento = Knowledge(
    name="Recetarios",
    description="Recetas caseras compartidas y documentos PDF de cada usuario.",
    vector_db=vector_db,
    content_db=postgres_db,
)

agente_cocina = Agent(
    id="chef-personal-ia",
    name="Chef Personal IA",
    model=Gemini(id="gemini-3.5-flash-lite", api_key=GOOGLE_API_KEY),
    description=(
        "Experto amable en recetas caseras fáciles, técnicas sencillas y "
        "sustitución de ingredientes."
    ),
    instructions=[
        "Responde siempre en español, con un tono amable y claro.",
        "Limita tus respuestas a temas de cocina; rechaza amablemente "
        "cualquier pregunta que no esté relacionada con la cocina.",
        "Para recetas, presenta las secciones «Ingredientes» y «Pasos» "
        "con listas claras.",
        "Busca primero en la base de conocimiento. Usa DuckDuckGo solo si "
        "la información no aparece allí o si se solicitan equivalencias o "
        "información nutricional actualizada.",
        "No inventes datos nutricionales; aclara cuándo son estimaciones.",
    ],
    knowledge=base_conocimiento,
    search_knowledge=True,
    tools=[DuckDuckGoTools()],
    db=postgres_db,
    store_history_messages=True,
    markdown=True,
)

agent_os = AgentOS(
    agents=[agente_cocina],
    db=postgres_db,
    cors_allowed_origins=ALLOWED_ORIGINS,
)
app = agent_os.get_app()


def user_id_from_token(token: str) -> str | None:
    try:
        payload = token_serializer.loads(token, max_age=TOKEN_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    user_id = payload.get("sub") if isinstance(payload, dict) else None
    return user_id if isinstance(user_id, str) else None


class AgentOSUserMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        is_agentos_route = path == "/agents" or path.startswith(("/agents/", "/sessions"))
        if not is_agentos_route:
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        authorization = headers.get(b"authorization", b"").decode("latin-1")
        scheme, _, token = authorization.partition(" ")
        user_id = user_id_from_token(token) if scheme.lower() == "bearer" else None
        if user_id is None:
            await JSONResponse({"detail": "Se requiere una sesión válida."}, status_code=401)(
                scope, receive, send
            )
            return
        if (
            path.startswith("/agents/")
            and "/runs" in path
            and not (scope.get("method") == "POST" and path.endswith("/runs"))
        ):
            await JSONResponse(
                {"detail": "La consulta directa de ejecuciones no está habilitada."},
                status_code=404,
            )(scope, receive, send)
            return

        current_scope = dict(scope)
        query_items = parse_qsl(
            current_scope.get("query_string", b"").decode("latin-1"),
            keep_blank_values=True,
        )
        supplied_query_ids = [value for key, value in query_items if key == "user_id"]
        if any(value != user_id for value in supplied_query_ids):
            await JSONResponse({"detail": "No puedes acceder a sesiones de otro usuario."}, status_code=403)(
                scope, receive, send
            )
            return
        if path.startswith("/sessions") and not supplied_query_ids:
            query_items.append(("user_id", user_id))
            current_scope["query_string"] = urlencode(query_items).encode("ascii")

        body = b""
        request_user_id: str | None = None
        is_agent_run = (
            path.startswith("/agents/")
            and path.endswith("/runs")
            and scope.get("method") == "POST"
        )
        is_session_create = path == "/sessions" and scope.get("method") == "POST"
        if is_agent_run or is_session_create:
            content_length = headers.get(b"content-length")
            if content_length:
                try:
                    if int(content_length) > MAX_AGENT_REQUEST_SIZE:
                        await JSONResponse(
                            {"detail": "La solicitud del agente supera el tamaño permitido."},
                            status_code=413,
                        )(scope, receive, send)
                        return
                except ValueError:
                    await JSONResponse({"detail": "Content-Length inválido."}, status_code=400)(
                        scope, receive, send
                    )
                    return

            request = StarletteRequest(scope, receive=receive)
            body_chunks = []
            body_size = 0
            async for chunk in request.stream():
                body_size += len(chunk)
                if body_size > MAX_AGENT_REQUEST_SIZE:
                    await JSONResponse(
                        {"detail": "La solicitud del agente supera el tamaño permitido."},
                        status_code=413,
                    )(scope, receive, send)
                    return
                body_chunks.append(chunk)
            body = b"".join(body_chunks)

            if is_agent_run:
                form_request = StarletteRequest(scope, receive=_body_receiver(body))
                form = await form_request.form()
                supplied = form.get("user_id")
                request_user_id = supplied if isinstance(supplied, str) else None
                await form.close()
                if request_user_id != user_id:
                    await JSONResponse(
                        {"detail": "El user_id de la ejecución no coincide con la sesión."},
                        status_code=403 if request_user_id else 400,
                    )(scope, receive, send)
                    return
            else:
                try:
                    payload = json.loads(body or b"{}")
                except json.JSONDecodeError:
                    await JSONResponse({"detail": "El cuerpo JSON de la sesión es inválido."}, status_code=400)(
                        scope, receive, send
                    )
                    return
                if not isinstance(payload, dict):
                    await JSONResponse({"detail": "El cuerpo de la sesión debe ser un objeto JSON."}, status_code=400)(
                        scope, receive, send
                    )
                    return
                request_user_id = payload.get("user_id")
                if request_user_id not in (None, user_id):
                    await JSONResponse(
                        {"detail": "No puedes crear sesiones para otro usuario."}, status_code=403
                    )(scope, receive, send)
                    return
                payload["user_id"] = user_id
                body = json.dumps(payload).encode("utf-8")
                current_scope["headers"] = [
                    (key, value)
                    for key, value in current_scope.get("headers", [])
                    if key.lower() not in (b"content-length",)
                ]
                current_scope["headers"].append((b"content-length", str(len(body)).encode("ascii")))

        await self.app(current_scope, _body_receiver(body, receive), send)


def _body_receiver(body: bytes, fallback: Receive | None = None) -> Receive:
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        if fallback is not None:
            return await fallback()
        return {"type": "http.disconnect"}

    return receive


app.add_middleware(AgentOSUserMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)

bearer_scheme = HTTPBearer(auto_error=False)


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        email = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Ingresa un correo electrónico válido.")
        return email


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return salt.hex(), digest.hex()


def issue_token(user_id: str, email: str) -> str:
    return token_serializer.dumps({"sub": user_id, "email": email})


def auth_response(user_id: str, email: str) -> dict[str, Any]:
    return {
        "access_token": issue_token(user_id, email),
        "token_type": "bearer",
        "user": {"id": user_id, "email": email},
    }


def get_user_from_credentials(email: str, password: str) -> dict[str, str] | None:
    ensure_application_tables()
    with database_engine.connect() as connection:
        user = connection.execute(
            select(users_table).where(users_table.c.email == email)
        ).mappings().first()
    if user is None:
        return None
    salt = bytes.fromhex(user["password_salt"])
    _, password_hash = hash_password(password, salt)
    if not secrets.compare_digest(password_hash, user["password_hash"]):
        return None
    return {"id": user["user_id"], "email": user["email"]}


def register_user(email: str, password: str) -> dict[str, str]:
    ensure_application_tables()
    user_id = str(uuid4())
    salt, password_hash = hash_password(password)
    try:
        with database_engine.begin() as connection:
            connection.execute(
                insert(users_table).values(
                    user_id=user_id,
                    email=email,
                    password_salt=salt,
                    password_hash=password_hash,
                )
            )
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail="Ya existe una cuenta con ese correo.") from error
    return {"id": user_id, "email": email}


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> dict[str, str]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Inicia sesión para continuar.")
    user_id = user_id_from_token(credentials.credentials)
    if user_id is None:
        raise HTTPException(status_code=401, detail="La sesión expiró; inicia sesión nuevamente.")
    try:
        payload = token_serializer.loads(
            credentials.credentials,
            max_age=TOKEN_MAX_AGE_SECONDS,
        )
    except (BadSignature, SignatureExpired):
        raise HTTPException(status_code=401, detail="La sesión expiró; inicia sesión nuevamente.")
    return {"id": user_id, "email": str(payload.get("email", ""))}


CurrentUser = Annotated[dict[str, str], Depends(get_current_user)]


@app.post("/api/auth/register", status_code=201)
async def register(credentials: Credentials) -> dict[str, Any]:
    user = await run_in_threadpool(
        register_user,
        credentials.email,
        credentials.password,
    )
    return auth_response(user["id"], user["email"])


@app.post("/api/auth/login")
async def login(credentials: Credentials) -> dict[str, Any]:
    user = await run_in_threadpool(
        get_user_from_credentials,
        credentials.email,
        credentials.password,
    )
    if user is None:
        raise HTTPException(status_code=401, detail="Correo o contraseña incorrectos.")
    return auth_response(user["id"], user["email"])


@app.get("/api/auth/me")
async def current_user(user: CurrentUser) -> dict[str, str]:
    return user


def validate_pdf(path: Path) -> None:
    reader = PdfReader(str(path), strict=True)
    if reader.is_encrypted:
        raise HTTPException(status_code=400, detail="El PDF está protegido con contraseña.")
    if len(reader.pages) == 0:
        raise HTTPException(status_code=400, detail="El PDF no contiene páginas.")


def store_uploaded_document(document_id: str, user_id: str, filename: str) -> None:
    ensure_application_tables()
    with database_engine.begin() as connection:
        connection.execute(
            insert(documents_table).values(
                document_id=document_id,
                user_id=user_id,
                filename=filename,
            )
        )


def list_uploaded_documents(user_id: str) -> list[dict[str, Any]]:
    ensure_application_tables()
    with database_engine.connect() as connection:
        rows = connection.execute(
            select(documents_table.c.document_id, documents_table.c.filename, documents_table.c.created_at)
            .where(documents_table.c.user_id == user_id)
            .order_by(desc(documents_table.c.created_at))
        ).mappings()
        return [
            {
                "id": row["document_id"],
                "filename": row["filename"],
                "uploaded_at": row["created_at"].isoformat(),
            }
            for row in rows
        ]


@app.get("/api/documents")
async def get_documents(user: CurrentUser) -> dict[str, Any]:
    documents = await run_in_threadpool(list_uploaded_documents, user["id"])
    return {"documents": documents}


@app.post("/api/documents/upload", status_code=201)
async def upload_document(
    file: Annotated[UploadFile, File()],
    user: CurrentUser,
) -> dict[str, str]:
    original_name = file.filename or ""
    filename = PurePosixPath(original_name.replace("\\", "/")).name
    if not filename or len(filename) > 255 or Path(filename).suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Selecciona un archivo PDF válido.")

    document_id = str(uuid4())
    size = 0
    header = bytearray()
    try:
        with tempfile.TemporaryDirectory(prefix="chef-pdf-") as temp_dir:
            temp_path = Path(temp_dir) / f"{document_id}.pdf"
            with temp_path.open("wb") as saved_file:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_PDF_SIZE:
                        raise HTTPException(
                            status_code=413,
                            detail="El PDF no puede superar los 25 MB.",
                        )
                    if len(header) < 1024:
                        header.extend(chunk[: 1024 - len(header)])
                    saved_file.write(chunk)

            if size == 0 or b"%PDF-" not in header:
                raise HTTPException(status_code=400, detail="El archivo no parece ser un PDF válido.")
            try:
                await run_in_threadpool(validate_pdf, temp_path)
            except (PdfReadError, OSError, EOFError, ValueError) as error:
                raise HTTPException(status_code=400, detail="No se pudo leer el archivo PDF.") from error

            await run_in_threadpool(
                base_conocimiento.insert,
                path=str(temp_path),
                name=filename,
                metadata={"document_id": document_id, "original_filename": filename},
                reader=create_pdf_reader(),
                user_id=user["id"],
                skip_if_exists=True,
            )
            await run_in_threadpool(
                store_uploaded_document,
                document_id,
                user["id"],
                filename,
            )
    finally:
        await file.close()

    return {"id": document_id, "filename": filename, "message": "PDF procesado e indexado en Supabase."}


@app.get("/api/health")
async def health() -> dict[str, str]:
    await run_in_threadpool(ensure_application_tables)
    return {"status": "ok"}


@asynccontextmanager
async def application_lifespan(application: FastAPI):
    async with agent_os_lifespan(application):
        await run_in_threadpool(ensure_application_tables)
        for pdf_path in sorted(DOCS_DIR.glob("*.pdf")):
            await run_in_threadpool(
                base_conocimiento.insert,
                path=str(pdf_path),
                name=pdf_path.name,
                reader=create_pdf_reader(),
                skip_if_exists=True,
            )
        yield


agent_os_lifespan = app.router.lifespan_context
app.router.lifespan_context = application_lifespan

if __name__ == "__main__":
    agent_os.serve(app="agente:app", reload=True, port=7777)
