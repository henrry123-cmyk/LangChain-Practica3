# Casa y Sazón — Chef Personal IA

Aplicación full-stack en español con FastAPI, LangChain `create_agent`, Gemini,
Supabase PostgreSQL/PgVector y una interfaz propia en React, TypeScript y Vite.
Permite iniciar sesión, conversar con memoria persistente, consultar PDFs con
citas y cargar recetarios privados por usuario.

## Arquitectura

- **API y autenticación:** FastAPI valida tokens Bearer firmados y guarda
  usuarios, documentos y metadatos de conversaciones en PostgreSQL.
- **Agente:** LangChain `create_agent` usa Gemini y un prompt en español limitado
  a gastronomía. Cada solicitud recibe herramientas ligadas al usuario validado.
- **RAG:** `buscar_en_recetarios` genera embeddings con `gemini-embedding-001`
  y consulta los vectores coseno en `ai.documentos_recetas`. Los archivos
  subidos se filtran por usuario; los PDF de `docs/` son compartidos. Las
  respuestas muestran el nombre exacto de archivo y, cuando está disponible,
  la página.
- **Búsqueda web:** `buscar_en_internet` consulta DuckDuckGo cuando el agente
  necesita información externa actual.
- **Memoria:** LangGraph `PostgresSaver` persiste el estado del agente usando un
  `thread_id` por conversación. Una tabla de metadatos propia relaciona cada
  hilo con su propietario y nombre; la API verifica esta relación antes de
  permitir lectura, escritura, renombrado o eliminación.
- **Frontend:** `frontend/` consume JSON de FastAPI, conserva el Bearer Token en
  la sesión del navegador y permite crear, abrir, renombrar y eliminar
  conversaciones.

## Requisitos

- Python 3.11 o posterior.
- Node.js 20.19+ o 22.12+ y npm.
- Proyecto Supabase con PostgreSQL y la extensión `vector`.
- Clave de Google AI Studio con acceso al modelo configurado.

## Configuración local

Desde PowerShell, en la raíz:

```powershell
if (-not (Test-Path .\venv)) { py -m venv venv }
.\venv\Scripts\Activate.ps1
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
python -m pip install -r requirements.txt
```

Completa `.env` localmente con estas variables; no compartas ni subas ese
archivo:

| Variable | Uso |
| --- | --- |
| `GOOGLE_API_KEY` | Credencial de Google AI Studio. |
| `GOOGLE_MODEL` | Modelo de chat; por defecto `gemini-3.5-flash-lite`. |
| `EMBEDDING_MODEL` | Modelo de vectores; por defecto `gemini-embedding-001`. |
| `SUPABASE_DB_URL` | URL PostgreSQL de Supabase con driver psycopg. |
| `APP_SECRET_KEY` | Secreto aleatorio de al menos 32 caracteres para tokens. |
| `FRONTEND_URL` | Origen de producción del frontend, si existe. |
| `CORS_ORIGINS` | Orígenes adicionales separados por comas. |

Genera un secreto local para `APP_SECRET_KEY`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

En Supabase, habilita `vector` desde **Database → Extensions** o ejecuta:

```sql
create extension if not exists vector;
```

La aplicación reutiliza la tabla `ai.documentos_recetas` y el formato de
metadatos de los fragmentos existente. Los embeddings se almacenan con 1536
dimensiones, que corresponde a la configuración de `gemini-embedding-001`
usada por el proyecto. El usuario de la base debe poder crear el esquema
`ai`, las tablas de aplicación y las tablas de checkpoints.

## Ejecutar en local

Terminal 1, desde la raíz:

```powershell
.\venv\Scripts\Activate.ps1
python agente.py
```

La API estará en `http://localhost:7777`, Swagger en
[`http://localhost:7777/docs`](http://localhost:7777/docs) y el estado de
servicio en [`http://localhost:7777/api/health`](http://localhost:7777/api/health).
En el primer inicio se preparan las tablas necesarias y se indexan los PDFs
compartidos que haya en `docs/`.

Terminal 2:

```powershell
cd frontend
Copy-Item .env.example .env
npm ci
npm run dev
```

Abre `http://localhost:5173`. Define `VITE_API_URL` en `frontend/.env` cuando
la API no esté en `http://localhost:7777`.

## Fragmentación de documentos

Los PDF se extraen página por página y se procesan con
`RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)`. Un
fragmento de 1000 caracteres mantiene suficiente contexto de una receta sin
producir pasajes demasiado grandes para recuperación y generación. El solape
de 200 caracteres reduce la pérdida de instrucciones o ingredientes cortados
entre fragmentos. Los metadatos guardan el nombre del archivo y el número de
página para que las respuestas puedan citar la fuente.

## API principal

- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- `GET /api/conversations`, `POST /api/conversations`
- `GET /api/conversations/{thread_id}/messages`
- `PATCH /api/conversations/{thread_id}`,
  `DELETE /api/conversations/{thread_id}`
- `POST /api/chat` con `thread_id` y `message`; devuelve JSON con `answer` y
  `sources`.
- `GET /api/documents`, `POST /api/documents/upload`
- `GET /api/health`

Las rutas privadas requieren el encabezado
`Authorization: Bearer <access_token>`. Los documentos PDF admiten hasta 25 MB.

## Pruebas y compilación

Desde la raíz, con el entorno virtual activo:

```powershell
python -m unittest discover -s tests -v
```

Desde `frontend/`:

```powershell
npm run build
npm run lint
```

Las pruebas unitarias simulan proveedores externos y el guardador para validar
autenticación, aislamiento, herramientas, citas e historial sin modificar la
base real. Para verificar llamadas reales a Gemini, DuckDuckGo y Supabase se
requieren credenciales y conectividad válidas.

## Despliegue en Render

El archivo `render.yaml` configura la API. Crea un servicio web desde el
repositorio y registra como secretos `GOOGLE_API_KEY`, `SUPABASE_DB_URL` y
`APP_SECRET_KEY`. Establece `FRONTEND_URL` o `CORS_ORIGINS` con el origen real
del frontend. El health check usa `/api/health`.

El frontend puede desplegarse como sitio estático con directorio raíz
`frontend/`, comando de compilación `npm ci && npm run build` y directorio
publicado `dist`. Configura `VITE_API_URL` con la URL HTTPS de la API antes de
compilar. En Supabase, usa una conexión PostgreSQL compatible con conexiones
persistentes para el guardador de checkpoints.
