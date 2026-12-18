import hashlib
import json
import os
import re
import secrets
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Annotated, Any
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from langchain.agents import create_agent
from langchain.tools import tool
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool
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
    text,
    update,
)
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from ddgs import DDGS


ROOT_DIR = Path(__file__).resolve().parent
DOCS_DIR = ROOT_DIR / "docs"
MAX_PDF_SIZE = 25 * 1024 * 1024
TOKEN_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
EMBEDDING_DIMENSIONS = 1536
VECTOR_TABLE = "ai.documentos_recetas"
SYSTEM_PROMPT = """Eres el Chef Personal IA de Casa y Sazón. Responde siempre en español, con tono amable y práctico.
Tu dominio se limita estrictamente a cocina, recetas, ingredientes, técnicas culinarias, gastronomía y nutrición relacionada con alimentos. Rechaza brevemente las solicitudes ajenas a ese dominio.
Cuando propongas una receta, organiza la respuesta en Ingredientes y Pasos. No inventes información ni afirmes haber consultado fuentes que no usaste.
Usa buscar_en_recetarios cuando una pregunta pueda responderse con los recetarios privados del usuario. Si empleas cualquier pasaje recuperado, cita de forma exacta el nombre del archivo que entrega la herramienta (por ejemplo: «Fuente: recetas.pdf»).
Usa buscar_en_internet cuando necesites información actual, precios, sustituciones o datos que no estén en los recetarios. Distingue la información web de la recuperada de los documentos y no inventes enlaces."""

load_dotenv(ROOT_DIR / ".env")

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "").strip()
SUPABASE_DB_URL = os.getenv("SUPABASE_DB_URL", "").strip()
APP_SECRET_KEY = os.getenv("APP_SECRET_KEY", "").strip()
CHAT_MODEL = os.getenv("GOOGLE_MODEL", "gemini-3.5-flash-lite").strip()
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001").strip()

if not GOOGLE_API_KEY or GOOGLE_API_KEY == "TU_API_KEY_AQUI":
    raise RuntimeError("Configura una GOOGLE_API_KEY válida en el archivo .env.")
if not SUPABASE_DB_URL.startswith(("postgresql+psycopg://", "postgresql://")):
    raise RuntimeError("Configura SUPABASE_DB_URL con una URL de conexión PostgreSQL de Supabase.")
if any(value in SUPABASE_DB_URL for value in ("[ID]", "[PASSWORD]", "[REGION]")):
    raise RuntimeError("Reemplaza los marcadores de SUPABASE_DB_URL en .env.")
if len(APP_SECRET_KEY) < 32 or APP_SECRET_KEY.startswith(
    ("REPLACE_", "REEMPLAZA_", "CHANGE_ME")
):
    raise RuntimeError(
        "Configura APP_SECRET_KEY en .env con una clave aleatoria de al menos 32 caracteres."
    )

token_serializer = URLSafeTimedSerializer(APP_SECRET_KEY, salt="chef-personal-auth-v1")
database_engine = create_engine(SUPABASE_DB_URL, pool_pre_ping=True)
chat_model = ChatGoogleGenerativeAI(
    model=CHAT_MODEL,
    google_api_key=GOOGLE_API_KEY,
    temperature=0,
)
embeddings = GoogleGenerativeAIEmbeddings(
    model=EMBEDDING_MODEL,
    google_api_key=GOOGLE_API_KEY,
    output_dimensionality=EMBEDDING_DIMENSIONS,
)
text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
)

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
conversations_table = Table(
    "chef_conversations",
    database_metadata,
    Column("thread_id", String(36), primary_key=True),
    Column(
        "user_id",
        String(36),
        ForeignKey("chef_users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("name", String(120), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

checkpointer_pool: ConnectionPool | None = None
checkpointer: PostgresSaver | None = None


def psycopg_dsn(database_url: str) -> str:
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def ensure_application_tables() -> None:
    with database_engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS ai"))
        connection.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS {VECTOR_TABLE} (
                    id VARCHAR PRIMARY KEY,
                    name VARCHAR,
                    meta_data JSONB DEFAULT '{{}}'::jsonb,
                    filters JSONB DEFAULT '{{}}'::jsonb,
                    content TEXT,
                    embedding VECTOR({EMBEDDING_DIMENSIONS}),
                    usage JSONB,
                    created_at TIMESTAMPTZ DEFAULT now(),
                    updated_at TIMESTAMPTZ,
                    content_hash VARCHAR,
                    content_id VARCHAR,
                    user_id VARCHAR
                )
                """
            )
        )
        connection.execute(
            text(f"ALTER TABLE {VECTOR_TABLE} ADD COLUMN IF NOT EXISTS user_id VARCHAR")
        )
        connection.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS idx_documentos_recetas_user_id "
                f"ON {VECTOR_TABLE} (user_id)"
            )
        )
        connection.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS idx_documentos_recetas_embedding "
                f"ON {VECTOR_TABLE} USING hnsw (embedding vector_cosine_ops)"
            )
        )
    database_metadata.create_all(database_engine)


def user_id_from_token(token: str) -> str | None:
    try:
        payload = token_serializer.loads(token, max_age=TOKEN_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    user_id = payload.get("sub") if isinstance(payload, dict) else None
    return user_id if isinstance(user_id, str) else None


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


class ConversationCreate(BaseModel):
    name: str = Field(default="Nueva conversación", min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("El nombre de la conversación no puede estar vacío.")
        return name


class ConversationRename(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("El nombre de la conversación no puede estar vacío.")
        return name


class ChatRequest(BaseModel):
    thread_id: str = Field(min_length=1, max_length=36)
    message: str = Field(min_length=1, max_length=20_000)

    @field_validator("message")
    @classmethod
    def normalize_message(cls, value: str) -> str:
        message = value.strip()
        if not message:
            raise ValueError("El mensaje no puede estar vacío.")
        return message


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


bearer_scheme = HTTPBearer(auto_error=False)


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


def validate_pdf(path: Path) -> None:
    reader = PdfReader(str(path), strict=True)
    if reader.is_encrypted:
        raise HTTPException(status_code=400, detail="El PDF está protegido con contraseña.")
    if len(reader.pages) == 0:
        raise HTTPException(status_code=400, detail="El PDF no contiene páginas.")


def document_chunks(path: Path) -> list[Document]:
    reader = PdfReader(str(path), strict=True)
    pages = [
        Document(page_content=page.extract_text() or "", metadata={"page": page_number})
        for page_number, page in enumerate(reader.pages, start=1)
    ]
    return [chunk for chunk in text_splitter.split_documents(pages) if chunk.page_content.strip()]


def index_pdf(
    path: Path,
    filename: str,
    document_id: str,
    user_id: str | None,
) -> None:
    content_id = f"{user_id or 'shared'}:{document_id}"
    existing_filter = (
        "content_id = :content_id OR (user_id IS NULL AND name = :filename)"
        if user_id is None
        else "content_id = :content_id"
    )
    with database_engine.connect() as connection:
        already_indexed = connection.execute(
            text(
                f"SELECT 1 FROM {VECTOR_TABLE} WHERE ({existing_filter}) LIMIT 1"
            ),
            {"content_id": content_id, "filename": filename},
        ).first()
    if already_indexed:
        return

    chunks = document_chunks(path)
    if not chunks:
        raise HTTPException(status_code=400, detail="El PDF no contiene texto que se pueda indexar.")
    vectors = embeddings.embed_documents([chunk.page_content for chunk in chunks])
    if len(vectors) != len(chunks) or any(len(vector) != EMBEDDING_DIMENSIONS for vector in vectors):
        raise RuntimeError("El proveedor de embeddings devolvió vectores con dimensiones inesperadas.")

    records = []
    for chunk, vector in zip(chunks, vectors):
        metadata = {
            "source": filename,
            "original_filename": filename,
            "document_id": document_id,
            "page": chunk.metadata.get("page"),
            "user_id": user_id,
        }
        records.append(
            {
                "id": str(uuid4()),
                "name": filename,
                "meta_data": json.dumps(metadata, ensure_ascii=False),
                "content": chunk.page_content,
                "embedding": "[" + ",".join(str(value) for value in vector) + "]",
                "content_hash": hashlib.sha256(chunk.page_content.encode("utf-8")).hexdigest(),
                "content_id": content_id,
                "user_id": user_id,
            }
        )
    statement = text(
        f"""
        INSERT INTO {VECTOR_TABLE}
            (id, name, meta_data, content, embedding, content_hash, content_id, user_id)
        VALUES
            (:id, :name, CAST(:meta_data AS jsonb), :content,
             CAST(:embedding AS vector), :content_hash, :content_id, :user_id)
        """
    )
    with database_engine.begin() as connection:
        connection.execute(statement, records)


def search_user_recipes(query: str, user_id: str) -> list[dict[str, Any]]:
    vector = embeddings.embed_query(query)
    if len(vector) != EMBEDDING_DIMENSIONS:
        raise RuntimeError("El proveedor de embeddings devolvió un vector con dimensiones inesperadas.")
    vector_value = "[" + ",".join(str(value) for value in vector) + "]"
    statement = text(
        f"""
        SELECT content,
               COALESCE(meta_data->>'source', meta_data->>'original_filename', name) AS source,
               meta_data->>'page' AS page
        FROM {VECTOR_TABLE}
        WHERE COALESCE(user_id, meta_data->>'user_id') IS NULL
           OR COALESCE(user_id, meta_data->>'user_id') = :user_id
        ORDER BY embedding <=> CAST(:embedding AS vector)
        LIMIT 5
        """
    )
    with database_engine.connect() as connection:
        rows = connection.execute(
            statement,
            {"user_id": user_id, "embedding": vector_value},
        ).mappings()
        return [
            {"source": row["source"], "page": row["page"], "content": row["content"]}
            for row in rows
        ]


def build_tools(user_id: str) -> list[Any]:
    @tool("buscar_en_recetarios")
    def search_recipes(query: str) -> str:
        """Busca pasajes relevantes en los recetarios privados y compartidos del usuario.

        Usa esta herramienta antes de responder preguntas que podrían estar en un PDF.
        Devuelve el nombre exacto de cada archivo para citarlo en la respuesta.
        """
        results = search_user_recipes(query, user_id)
        return json.dumps({"results": results}, ensure_ascii=False)

    @tool("buscar_en_internet")
    def search_web(query: str) -> str:
        """Busca información web actual sobre cocina, sustituciones o precios."""
        results = list(DDGS().text(query, max_results=5))
        return json.dumps(
            {
                "results": [
                    {
                        "title": item.get("title", ""),
                        "url": item.get("href", ""),
                        "snippet": item.get("body", ""),
                    }
                    for item in results
                ]
            },
            ensure_ascii=False,
        )

    return [search_recipes, search_web]


def make_agent(user_id: str):
    if checkpointer is None:
        raise RuntimeError("El almacenamiento persistente del agente no está inicializado.")
    return create_agent(
        model=chat_model,
        tools=build_tools(user_id),
        system_prompt=SYSTEM_PROMPT,
        checkpointer=checkpointer,
    )


def conversation_for_user(thread_id: str, user_id: str) -> dict[str, Any]:
    with database_engine.connect() as connection:
        row = connection.execute(
            select(conversations_table).where(
                conversations_table.c.thread_id == thread_id,
                conversations_table.c.user_id == user_id,
            )
        ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="No se encontró esa conversación.")
    return dict(row)


def list_conversations_for_user(user_id: str) -> list[dict[str, Any]]:
    with database_engine.connect() as connection:
        rows = connection.execute(
            select(conversations_table)
            .where(conversations_table.c.user_id == user_id)
            .order_by(desc(conversations_table.c.updated_at))
            .limit(100)
        ).mappings()
        return [
            {
                "thread_id": row["thread_id"],
                "name": row["name"],
                "created_at": row["created_at"].isoformat(),
                "updated_at": row["updated_at"].isoformat(),
            }
            for row in rows
        ]


def create_conversation_for_user(name: str, user_id: str) -> dict[str, Any]:
    thread_id = str(uuid4())
    with database_engine.begin() as connection:
        row = connection.execute(
            insert(conversations_table)
            .values(thread_id=thread_id, user_id=user_id, name=name)
            .returning(
                conversations_table.c.thread_id,
                conversations_table.c.name,
                conversations_table.c.created_at,
                conversations_table.c.updated_at,
            )
        ).mappings().one()
    return {
        "thread_id": row["thread_id"],
        "name": row["name"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def rename_conversation_for_user(thread_id: str, user_id: str, name: str) -> None:
    with database_engine.begin() as connection:
        connection.execute(
            update(conversations_table)
            .where(
                conversations_table.c.thread_id == thread_id,
                conversations_table.c.user_id == user_id,
            )
            .values(name=name, updated_at=func.now())
        )


def delete_conversation_for_user(thread_id: str, user_id: str) -> None:
    with database_engine.begin() as connection:
        connection.execute(
            conversations_table.delete().where(
                conversations_table.c.thread_id == thread_id,
                conversations_table.c.user_id == user_id,
            )
        )


def message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            item["text"]
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        )
    return ""


def sources_from_tool_message(message: ToolMessage) -> list[dict[str, str]]:
    content = message_text(message.content)
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return []
    sources: list[dict[str, str]] = []
    for item in payload.get("results", []):
        if message.name == "buscar_en_recetarios" and item.get("source"):
            label = str(item["source"])
            if item.get("page"):
                label += f", página {item['page']}"
            sources.append({"name": label})
        elif message.name == "buscar_en_internet" and item.get("url"):
            sources.append(
                {
                    "name": str(item.get("title") or item["url"]),
                    "url": str(item["url"]),
                }
            )
    return sources


def collect_response_sources(messages: list[Any]) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, ToolMessage):
            sources.extend(sources_from_tool_message(message))
    unique_sources: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for source in sources:
        key = (source["name"], source.get("url", ""))
        if key not in seen:
            unique_sources.append(source)
            seen.add(key)
    return list(reversed(unique_sources))


def state_messages_for_user(thread_id: str, user_id: str) -> list[dict[str, Any]]:
    agent = make_agent(user_id)
    state = agent.get_state({"configurable": {"thread_id": thread_id}})
    values = state.values if state else {}
    stored_messages = values.get("messages", [])
    output: list[dict[str, Any]] = []
    pending_sources: list[dict[str, str]] = []
    for message in stored_messages:
        if isinstance(message, ToolMessage):
            pending_sources.extend(sources_from_tool_message(message))
        elif isinstance(message, HumanMessage):
            output.append({"role": "user", "content": message_text(message.content), "sources": []})
        elif isinstance(message, AIMessage):
            content = message_text(message.content)
            if content:
                output.append(
                    {
                        "role": "assistant",
                        "content": content,
                        "sources": pending_sources,
                    }
                )
                pending_sources = []
    return output


def run_agent(agent: Any, thread_id: str, message: str) -> dict[str, Any]:
    return agent.invoke(
        {"messages": [{"role": "user", "content": message}]},
        {"configurable": {"thread_id": thread_id}},
    )


def update_conversation_timestamp(thread_id: str) -> None:
    with database_engine.begin() as connection:
        connection.execute(
            update(conversations_table)
            .where(conversations_table.c.thread_id == thread_id)
            .values(updated_at=func.now())
        )


def get_cors_origins() -> list[str]:
    configured = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "").split(",")
        if origin.strip()
    ]
    frontend_url = os.getenv("FRONTEND_URL", "").strip()
    return list(
        dict.fromkeys(
            ["http://localhost:5173", "http://localhost:3000", *configured]
            + ([frontend_url] if frontend_url else [])
        )
    )


@asynccontextmanager
async def application_lifespan(application: FastAPI):
    global checkpointer_pool, checkpointer
    await run_in_threadpool(ensure_application_tables)
    dsn = psycopg_dsn(SUPABASE_DB_URL)
    checkpointer_pool = ConnectionPool(
        conninfo=dsn,
        min_size=1,
        max_size=10,
        kwargs={"autocommit": True, "prepare_threshold": 0},
        open=False,
    )
    try:
        checkpointer_pool.open(wait=True)
        checkpointer = PostgresSaver(checkpointer_pool)
        await run_in_threadpool(checkpointer.setup)
        application.state.postgres_checkpointer = checkpointer
        application.state.postgres_pool = checkpointer_pool
        for pdf_path in sorted(DOCS_DIR.glob("*.pdf")):
            document_id = hashlib.sha256(pdf_path.name.encode("utf-8")).hexdigest()[:36]
            await run_in_threadpool(index_pdf, pdf_path, pdf_path.name, document_id, None)
        yield
    finally:
        application.state.postgres_checkpointer = None
        application.state.postgres_pool = None
        checkpointer = None
        if checkpointer_pool is not None:
            checkpointer_pool.close()
        checkpointer_pool = None


app = FastAPI(title="Casa y Sazón — Chef Personal IA", lifespan=application_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)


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


@app.get("/api/conversations")
async def list_conversations(user: CurrentUser) -> dict[str, Any]:
    conversations = await run_in_threadpool(list_conversations_for_user, user["id"])
    return {"conversations": conversations}


@app.post("/api/conversations", status_code=201)
async def create_conversation(
    request: ConversationCreate,
    user: CurrentUser,
) -> dict[str, Any]:
    return await run_in_threadpool(
        create_conversation_for_user,
        request.name,
        user["id"],
    )


@app.get("/api/conversations/{thread_id}/messages")
async def get_conversation_messages(
    thread_id: str,
    user: CurrentUser,
) -> dict[str, Any]:
    await run_in_threadpool(conversation_for_user, thread_id, user["id"])
    messages = await run_in_threadpool(state_messages_for_user, thread_id, user["id"])
    return {"messages": messages}


@app.patch("/api/conversations/{thread_id}")
async def rename_conversation(
    thread_id: str,
    request: ConversationRename,
    user: CurrentUser,
) -> dict[str, str]:
    await run_in_threadpool(conversation_for_user, thread_id, user["id"])
    await run_in_threadpool(
        rename_conversation_for_user,
        thread_id,
        user["id"],
        request.name,
    )
    return {"thread_id": thread_id, "name": request.name}


@app.delete("/api/conversations/{thread_id}", status_code=204)
async def delete_conversation(thread_id: str, user: CurrentUser) -> None:
    await run_in_threadpool(conversation_for_user, thread_id, user["id"])
    if checkpointer is None:
        raise HTTPException(status_code=503, detail="El almacenamiento de conversaciones no está listo.")
    await run_in_threadpool(checkpointer.delete_thread, thread_id)
    await run_in_threadpool(delete_conversation_for_user, thread_id, user["id"])


@app.post("/api/chat")
async def chat(request: ChatRequest, user: CurrentUser) -> dict[str, Any]:
    await run_in_threadpool(conversation_for_user, request.thread_id, user["id"])
    agent = make_agent(user["id"])
    result = await run_in_threadpool(
        run_agent,
        agent,
        request.thread_id,
        request.message,
    )
    messages = result.get("messages", [])
    answer_message = next(
        (
            message
            for message in reversed(messages)
            if isinstance(message, AIMessage) and message_text(message.content)
        ),
        None,
    )
    if answer_message is None:
        raise HTTPException(status_code=502, detail="El agente no devolvió una respuesta.")
    answer = message_text(answer_message.content)
    sources = collect_response_sources(messages)
    recipe_sources = list(
        dict.fromkeys(
            source["name"].split(", página", maxsplit=1)[0]
            for source in sources
            if not source.get("url")
        )
    )
    if recipe_sources and not all(source in answer for source in recipe_sources):
        answer = f"{answer.rstrip()}\n\n**Fuente: {', '.join(recipe_sources)}**"
    await run_in_threadpool(update_conversation_timestamp, request.thread_id)
    return {"thread_id": request.thread_id, "answer": answer, "sources": sources}


def store_uploaded_document(document_id: str, user_id: str, filename: str) -> None:
    with database_engine.begin() as connection:
        connection.execute(
            insert(documents_table).values(
                document_id=document_id,
                user_id=user_id,
                filename=filename,
            )
        )


def list_uploaded_documents(user_id: str) -> list[dict[str, Any]]:
    with database_engine.connect() as connection:
        rows = connection.execute(
            select(
                documents_table.c.document_id,
                documents_table.c.filename,
                documents_table.c.created_at,
            )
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
            await run_in_threadpool(index_pdf, temp_path, filename, document_id, user["id"])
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


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("agente:app", host="0.0.0.0", port=7777, reload=False)
