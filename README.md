# Casa y Sazón — Chef Personal IA

Aplicación full-stack en español con Agno 3.3.2, Gemini, AgentOS, PostgreSQL
de Supabase y búsqueda vectorial híbrida con PgVector. Incluye registro e
inicio de sesión, sesiones privadas, chat en streaming y carga de recetarios PDF.

## Requisitos

- Python 3.10 o posterior.
- Node.js 20.19+ o 22.12+ y npm.
- Un proyecto Supabase con acceso a PostgreSQL y la extensión `vector`.
- Una clave de Google AI Studio para Gemini.

## Configuración

Instala las dependencias del backend en el entorno virtual:

```powershell
if (-not (Test-Path .\venv)) { py -m venv venv }
.\venv\Scripts\Activate.ps1
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
python -m pip install -r requirements.txt
```

Completa `.env` con una clave de Google AI Studio y la URL de conexión de tu
proyecto Supabase:

```dotenv
GOOGLE_API_KEY="tu-clave-de-google-ai-studio"
SUPABASE_DB_URL="postgresql+psycopg://postgres.[ID]:[PASSWORD]@aws-0-[REGION].pooler.supabase.com:5432/postgres?sslmode=require"
APP_SECRET_KEY="una-clave-aleatoria-larga-de-al-menos-32-caracteres"
```

Genera un secreto para `APP_SECRET_KEY` sin compartirlo:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Usa el host y la contraseña de conexión de tu proyecto Supabase. Si la
contraseña contiene caracteres reservados en una URL, codifícala para URL.
Activa `vector` desde **Supabase → Database → Extensions** o ejecuta en SQL
Editor:

```sql
create extension if not exists vector;
```

La autenticación es propia de FastAPI: los usuarios y el catálogo de PDFs se
guardan en PostgreSQL; las contraseñas se almacenan con PBKDF2 y las sesiones
de AgentOS usan `user_id`. Los tokens firmados duran siete días. Los recetarios
de `docs/` son compartidos; los PDFs subidos se indexan con el alcance del
usuario autenticado.

## Ejecutar el backend

Desde la raíz del proyecto:

```powershell
.\venv\Scripts\Activate.ps1
python agente.py
```

El backend escucha en `http://localhost:7777`. La documentación Swagger está
en [`http://localhost:7777/docs`](http://localhost:7777/docs). Al iniciar,
AgentOS prepara sus tablas, se asegura el esquema de autenticación y se indexan
los PDFs existentes en `docs/` en la tabla PgVector `documentos_recetas`.

## Ejecutar el frontend

En otra terminal:

```powershell
cd frontend
npm install
Copy-Item .env.example .env
npm run dev
```

Abre [`http://localhost:5173`](http://localhost:5173). El frontend usa
`VITE_API_URL=http://localhost:7777` por defecto. El backend permite CORS desde
`http://localhost:5173` y `http://localhost:3000`.

## API principal

- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- AgentOS: `/agents` y `/sessions` para ejecución e historial de conversaciones
- `POST /api/documents/upload` y `GET /api/documents`
- `GET /api/health`

Las rutas de AgentOS requieren el token Bearer emitido por el backend. El
middleware liga cada operación de sesiones y ejecuciones al `user_id` del token.
Los uploads aceptan PDF de hasta 25 MB; el archivo se valida, indexa y elimina
del almacenamiento temporal.
