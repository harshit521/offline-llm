# Offline LLM

A private, fully local AI workspace. Offline LLM runs a React web interface and a
FastAPI backend on your machine, drives local GGUF models through `llama.cpp`, and
keeps conversations, document embeddings, and settings on local disk. No cloud API
keys are required at runtime.

## Contents

1. [Architecture](#1-architecture)
2. [Features](#2-features)
3. [Prerequisites](#3-prerequisites)
4. [Installation](#4-installation)
5. [Models](#5-models)
6. [Configuration](#6-configuration)
7. [Running the Application](#7-running-the-application)
8. [Verify the Setup](#8-verify-the-setup)
9. [Using the Application](#9-using-the-application)
10. [API Reference](#10-api-reference)
11. [Testing and CI](#11-testing-and-ci)
12. [Troubleshooting](#12-troubleshooting)
13. [Security and Privacy](#13-security-and-privacy)
14. [Repository Maintenance](#14-repository-maintenance)

## 1. Architecture

| Layer | Technology | Responsibility |
| --- | --- | --- |
| Web UI | React 19, TypeScript, Vite 6, Tailwind CSS 3, React Router 6 | Workspace, conversations, documents, models, system status, settings |
| Backend API | Python 3.11+, FastAPI 0.162, Pydantic 2.12, Uvicorn | REST + SSE endpoints, validation, concurrency control, telemetry |
| Persistence | SQLAlchemy 2.1 + SQLite | Models, conversations, messages, memory summaries, documents, chunks, vectors, migrations |
| Local inference | `llama.cpp` (`llama-server`) + GGUF files | OpenAI-compatible chat and embeddings HTTP servers |
| Document / RAG | `pypdf`, `python-docx`, NumPy, optional Chroma 1.5.9 | Text extraction, chunking, embeddings, cosine retrieval, citations |
| Tests | Python `unittest`, Vitest 5, Testing Library | Backend and frontend unit suites; optional manual integration scripts |

```mermaid
flowchart LR
  Browser["Browser<br/>React SPA + Vite :5173"] -->|"REST + SSE<br/>VITE_API_URL"| API["FastAPI backend<br/>Uvicorn :8000"]

  API --> DB[("SQLite<br/>api/database.sqlite")]
  API --> Docs["Document originals<br/>api/documents"]
  API --> Models["GGUF model files<br/>api/models"]
  API --> VecBackend{"Vector backend"}

  VecBackend -->|"default"| VecSQLite[("SQLite float32 blobs<br/>search with NumPy")]
  VecBackend -->|"optional"| Chroma[("Chroma<br/>api/vectordb")]

  API --> ChatMgr["Managed chat runtime"]
  ChatMgr --> ChatServer["llama-server<br/>ports 8081-8181 or external :8080"]
  ChatServer --> ChatModel["Chat GGUF<br/>Qwen3.5-0.8B-Q8_0.gguf"]

  API --> EmbedMgr["Managed embedding runtime"]
  EmbedMgr --> EmbedServer["llama-server --embeddings<br/>ports 8200-8299 or external URL"]
  EmbedServer --> EmbedModel["Embedding GGUF<br/>nomic-embed-text-v1.5.Q8_0.gguf"]

  API -.->|"explicit download only"| HF["Hugging Face or mirror<br/>HF_ENDPOINT"]
```

- The frontend talks only to the FastAPI backend, never directly to `llama-server`.
- Chat and embeddings use **separate** `llama-server` processes and port ranges, so loading or unloading a chat model does not interrupt document indexing.
- Models are managed by the backend by default. An externally started `llama-server` at `LLAMA_BASE_URL` is used only as a fallback when no managed chat model is loaded.
- The backend owns the SQLite schema. On startup `init_db()` creates missing tables, runs versioned migrations from `api/migrations.py`, and ensures indexes. No manual SQL setup is required.
- Model download is the only network operation during normal use, and it happens only when you request a download. Chat, embeddings, document storage, and retrieval run locally.

## 2. Features

- **Local chat workspace** — streaming (SSE) or non-streaming chat, model selector, regeneration of a specific assistant turn, persistent conversations, and Markdown rendering.
- **Persisted settings** — temperature, top-p, top-k sampling, max tokens, streaming on/off, default model, and the per-chat "Answer from my documents" toggle are stored in the browser and applied to requests.
- **Model lifecycle** — register existing GGUF files or download a single GGUF from Hugging Face with SSE byte progress; validate GGUF magic bytes; load, unload, and delete models; one managed chat server at a time.
- **Local document knowledge base (RAG)** — upload PDF, DOCX, TXT, or Markdown; background extraction, chunking, embedding, and storage; enable/disable documents; chunk preview; duplicate detection by SHA-256; re-index individual or all stale documents; retrieval-only search; cited answers with `sources`.
- **Separate embedding model lifecycle** — the embedding model is configured independently, starts lazily on first use, and can run on its own port range or point at an external embedding server.
- **Conversation memory** — when the model context budget is exceeded, the oldest turns are trimmed and summarized locally; the summary is reused until the source messages change and is injected as reference information.
- **Real system status** — live runtime, embedding server, vector backend, document/model counts, process RSS, disk usage, generation busy state, retrieval settings, and in-process request/chat/error telemetry.
- **Maintenance controls** — capability-gated clear chat history and clear indexed documents actions; cache clearing is reported unsupported because there is no persistent disk cache to clear.
- **Concurrency safety** — only one generation runs at a time; overlapping chat or RAG requests receive `409` with `Retry-After: 1` instead of being queued.

## 3. Prerequisites

| Requirement | Version / notes | Check command |
| --- | --- | --- |
| Python | 3.11+ (3.13 tested in CI) | `python3 --version` (macOS/Linux), `py -3 --version` (Windows) |
| Node.js + npm | Node 20+ (22 tested in CI); npm comes with Node | `node --version` and `npm --version` |
| Git | Any recent version | `git --version` |
| `llama.cpp` | `llama-server` binary available on `PATH` or via `LLAMA_SERVER_BIN` | `llama-server --version` |
| Disk space | ~1 GB for the two models in this guide, plus Python/Node dependencies and your documents | — |

Optional:

- SQLite CLI (`sqlite3`) for inspecting the local database. Not required by the application.
- `chromadb` (via `api/requirements-chroma.txt`) only when using `VECTOR_BACKEND=chroma`.
- Internet access once to install dependencies and download model files. After models are present, the app works offline.

You do **not** need to start `llama-server` manually; the backend starts and stops managed chat and embedding servers itself.

## 4. Installation

Run commands from the repository root unless noted. On Windows, use PowerShell and the Windows commands shown.

### 4.1 Clone the repository

```bash
git clone <repository-url> offline-llm
cd offline-llm
```

Replace `<repository-url>` with your repository URL. If the project is already cloned, just `cd` into it.

### 4.2 Install `llama.cpp` (`llama-server`)

The backend launches `llama-server` for both chat and embeddings.

#### macOS

```bash
brew install llama.cpp
llama-server --version
```

Expected: a version/build line such as `version: 0.7.0 (build ...)` — the exact number varies. If `llama-server` is not found, `brew upgrade llama.cpp` or check that Homebrew's bin directory is on `PATH`.

#### Windows (PowerShell)

```powershell
winget install llama.cpp
llama-server --version
```

Reopen PowerShell after installation so `PATH` updates. If `winget` is unavailable, build from source (below) or use the official `llama.cpp` installation instructions.

#### Linux

If Linuxbrew is available:

```bash
brew install llama.cpp
llama-server --version
```

Alternatively, build from source (works on macOS and Windows too). On Ubuntu/Debian install the build tools first. Run this from your home directory (or any folder outside the offline-llm repository), then return to the repository root:

```bash
sudo apt update
sudo apt install -y git cmake build-essential
cd ~
git clone https://github.com/ggml-org/llama.cpp.git
cd llama.cpp
cmake -B build
cmake --build build --config Release -j
./build/bin/llama-server --version
```

Then `cd` back to your `offline-llm` repository directory. For Fedora/RHEL-style systems, use the equivalent `sudo dnf install -y git cmake gcc-c++ make` packages. For Windows source builds, install Visual Studio 2022 with the "Desktop development with C++" workload, Git, and CMake, then run the same `git clone` / `cmake` commands from a Developer PowerShell; the binary is `build\bin\Release\llama-server.exe`.

To use a source-built binary without adding it to `PATH`, set `LLAMA_SERVER_BIN` in `api/.env` to its absolute path. On macOS/Linux, adding the build directory to `PATH` is also enough:

```bash
export PATH="/path/to/llama.cpp/build/bin:$PATH"
llama-server --version
```

GPU acceleration is optional; `llama.cpp` builds with Metal by default on macOS and has CUDA/Vulkan options documented in the [llama.cpp build guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md).

### 4.3 Backend setup

#### macOS / Linux

```bash
cd api
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
cd ..
```

#### Windows (PowerShell)

```powershell
cd api
py -3 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
cd ..
```

If PowerShell blocks script activation, either allow it for the current process with `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` before running `Activate.ps1`, or use Command Prompt with `venv\Scripts\activate.bat`.

The backend dependencies are pinned in `api/requirements.txt` (FastAPI, Uvicorn, HTTPX, Pydantic, Python-dotenv, SQLAlchemy, python-multipart, pypdf, python-docx, NumPy). The optional Chroma backend is separate:

```bash
# Only if you plan to use VECTOR_BACKEND=chroma (with the venv activated)
cd api
python -m pip install -r requirements-chroma.txt
cd ..
```

### 4.4 Frontend setup

The existing lockfile needs legacy peer resolution because `eslint-plugin-react` does not yet declare ESLint 10 support.

#### macOS / Linux

```bash
cd web
npm install --legacy-peer-deps
cp .env.example .env.local
cd ..
```

#### Windows (PowerShell)

```powershell
cd web
npm install --legacy-peer-deps
Copy-Item .env.example .env.local
cd ..
```

`web/.env.example` contains `VITE_API_URL=http://127.0.0.1:8000`, which is also the frontend fallback if `.env.local` is absent. Restart the Vite dev server after changing any `VITE_*` variable.

### 4.5 Database setup

No separate database command is needed:

- The default database file is `api/database.sqlite` (override with `DATABASE_URL`).
- On backend startup, the FastAPI lifespan calls `init_db()`, creates the SQLite database if needed, enables WAL mode and foreign keys, creates tables, applies migrations, and ensures indexes.
- `api/database.sqlite` and its WAL/SHM/backup sidecars are local runtime files and are ignored by git.

Optional check after the backend has started once:

```bash
sqlite3 api/database.sqlite ".tables"
```

Expected tables include `conversation_memory`, `conversations`, `messages`, `models`, `rag_chunks`, `rag_documents`, `rag_vectors`, and `schema_migrations`.

```bash
sqlite3 api/database.sqlite "PRAGMA integrity_check;"
```

Expected output: `ok`.

If `sqlite3` is not installed on Windows, the API verification in [Section 8](#8-verify-the-setup) is sufficient. To reset local application data during development, stop the backend and delete the database file (and optional `api/documents`, `api/vectordb` directories); the next startup recreates the schema. This deletes conversations, documents, and indexes permanently.

## 5. Models

Offline LLM uses two separate GGUF models:

| Purpose | Model | Hugging Face repo | Filename in `api/models/` | Approximate size |
| --- | --- | --- | --- | --- |
| Chat | Qwen3.5-0.8B Q8_0 | `ggml-org/Qwen3.5-0.8B-GGUF` | `Qwen3.5-0.8B-Q8_0.gguf` | ~834 MB (833,590,240 bytes) |
| Embeddings (RAG) | nomic-embed-text-v1.5 Q8_0 | `nomic-ai/nomic-embed-text-v1.5-GGUF` | `nomic-embed-text-v1.5.Q8_0.gguf` | ~146 MB (146,146,432 bytes) |

Verified source pages:

- Chat: <https://huggingface.co/ggml-org/Qwen3.5-0.8B-GGUF>
- Embeddings: <https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF>

The backend's download endpoint builds URLs as `{HF_ENDPOINT}/{repo_id}/resolve/main/{filename}` and validates the downloaded file's GGUF magic bytes before registering it. Files must end in `.gguf` and stay inside `MODELS_DIR`.

You can download the files with `curl` before the first launch, or start the app (Section 7) and use the **Models** page for the chat model. The embedding model should be placed in `api/models/` with `curl` so it is not registered as a chat model.

### 5.1 Chat model

**Option A — download from the Models page (easiest):** after starting the app (Section 7), open **Models** (`/models`), choose **Download a GGUF model**, and enter:

- Repository: `ggml-org/Qwen3.5-0.8B-GGUF`
- GGUF filename: `Qwen3.5-0.8B-Q8_0.gguf`
- Context window: `4096` (the backend default)

Click **Start download**. Progress is streamed as SSE; on completion the model is validated and registered automatically.

**Option B — download with `curl`, then register:**

macOS / Linux:

```bash
mkdir -p api/models
curl -L --fail --retry 3 \
  -o api/models/Qwen3.5-0.8B-Q8_0.gguf \
  "https://huggingface.co/ggml-org/Qwen3.5-0.8B-GGUF/resolve/main/Qwen3.5-0.8B-Q8_0.gguf"
```

Windows PowerShell:

```powershell
New-Item -ItemType Directory -Force api\models | Out-Null
curl.exe -L --fail --retry 3 `
  -o "api\models\Qwen3.5-0.8B-Q8_0.gguf" `
  "https://huggingface.co/ggml-org/Qwen3.5-0.8B-GGUF/resolve/main/Qwen3.5-0.8B-Q8_0.gguf"
```

Register it in the **Models** page (**Register a local file**: path `Qwen3.5-0.8B-Q8_0.gguf`, display name `Qwen3.5 0.8B`, context `4096`), or with the backend running:

```bash
curl -X POST http://127.0.0.1:8000/api/models \
  -H "Content-Type: application/json" \
  -d '{"path":"Qwen3.5-0.8B-Q8_0.gguf","name":"Qwen3.5 0.8B","context":4096}'
```

Registration rejects missing files, non-GGUF files, duplicates (`409`), and paths outside `MODELS_DIR`.

### 5.2 Embedding model

Download the embedding model directly into `api/models/`; do **not** register it as a chat model. The backend reads it by `EMBEDDING_MODEL_FILE`.

macOS / Linux:

```bash
mkdir -p api/models
curl -L --fail --retry 3 \
  -o api/models/nomic-embed-text-v1.5.Q8_0.gguf \
  "https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q8_0.gguf"
```

Windows PowerShell:

```powershell
New-Item -ItemType Directory -Force api\models | Out-Null
curl.exe -L --fail --retry 3 `
  -o "api\models\nomic-embed-text-v1.5.Q8_0.gguf" `
  "https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q8_0.gguf"
```

Then configure `api/.env` (create it from `api/.env.example` if you have not already):

```dotenv
EMBEDDING_MODEL_FILE=nomic-embed-text-v1.5.Q8_0.gguf
EMBEDDING_POOLING=mean
# nomic models need task prefixes; keep the quotes to preserve the space.
EMBEDDING_DOC_PREFIX="search_document: "
EMBEDDING_QUERY_PREFIX="search_query: "
```

Restart the backend after editing `api/.env` because settings are read at import/startup. The backend starts a separate managed embedding `llama-server` lazily on the first document upload, search, or RAG chat, using ports `8200`–`8299` by default. Alternatively set `EMBEDDING_BASE_URL` to use an embedding server you run yourself; then no managed embedding process starts and `EMBEDDING_DOC_PREFIX`/`EMBEDDING_QUERY_PREFIX` still apply to client requests.

If neither `EMBEDDING_MODEL_FILE` nor `EMBEDDING_BASE_URL` is configured, normal chat still works, but document indexing/search/RAG is unavailable and the Documents page shows a warning. Check configuration and warnings with `GET /api/rag/embedding`.

### 5.3 Verify model files

macOS / Linux:

```bash
ls -lh api/models
shasum -a 256 api/models/Qwen3.5-0.8B-Q8_0.gguf api/models/nomic-embed-text-v1.5.Q8_0.gguf
```

Windows PowerShell:

```powershell
Get-ChildItem api\models
Get-FileHash api\models\Qwen3.5-0.8B-Q8_0.gguf -Algorithm SHA256
Get-FileHash api\models\nomic-embed-text-v1.5.Q8_0.gguf -Algorithm SHA256
```

Expected sizes are approximately `834 MB` for the chat model and `146 MB` for the embedding model. Optional integrity check against the SHA-256 LFS hashes published by the linked Hugging Face repositories when this guide was written (`SHA256` output from `Get-FileHash` is uppercase; compare case-insensitively):

| File | Published SHA-256 |
| --- | --- |
| `Qwen3.5-0.8B-Q8_0.gguf` | `49738991d8d1441056f9048043a518bf61ff8c83bb51eed9b621358f7797da30` |
| `nomic-embed-text-v1.5.Q8_0.gguf` | `3e24342164b3d94991ba9692fdc0dd08e3fd7362e0aacc396a9a5c54a544c3b7` |

Upstream re-conversions can change the chat file's hash/size; the backend requires a valid GGUF file and does not require a specific checksum. To use a Hugging Face mirror, set `HF_ENDPOINT` in `api/.env` before downloading from the Models page or download manually with `curl`.

## 6. Configuration

### 6.1 Backend environment variables

Copy `api/.env.example` to `api/.env`. All settings have defaults; environment variables already set by the process take precedence over `.env`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///api/database.sqlite` | SQLAlchemy database URL for registry, conversations, memory, and RAG metadata/vectors |
| `MODELS_DIR` | `api/models` | Directory for downloaded/registered GGUF files; all model paths must stay inside it |
| `MODEL_LOG_DIR` | `api/logs` | Log output from managed `llama-server` processes |
| `LLAMA_BASE_URL` | `http://127.0.0.1:8080` | External `llama-server` fallback used only when no managed chat model is loaded |
| `LLAMA_SERVER_BIN` | `llama-server` | Binary name or absolute path used for managed chat and embedding servers |
| `MODEL_PORT_START` / `MODEL_PORT_END` | `8081` / `8181` | Port scan range for the managed chat server |
| `MODEL_LOAD_TIMEOUT` | `180` | Seconds to wait for managed `llama-server` `/health` readiness |
| `MODEL_STOP_TIMEOUT` | `15` | Seconds to wait for graceful stop before force-killing a managed server |
| `DEFAULT_MODEL_CONTEXT` | `4096` | Context window used when registering/downloading a model without an explicit context |
| `MAX_MODEL_CONTEXT` | `131072` | Upper bound accepted for a model's context window |
| `MODEL_GPU_LAYERS` | unset | Passed to managed `llama-server` as `-ngl`; unset uses llama.cpp defaults |
| `MODEL_THREADS` | unset | Passed to managed `llama-server` as `-t` |
| `MODEL_REASONING` | `off` | Reasoning/thinking mode for supporting models: `on`, `off`, or `auto` |
| `MAX_CHAT_TOKENS` | `8192` | Upper bound for `max_tokens` accepted by the chat API |
| `HF_ENDPOINT` | `https://huggingface.co` | Hugging Face base URL or mirror used by model downloads |
| `DOWNLOAD_CHUNK_SIZE` | `1048576` | Streaming download chunk size in bytes |
| `DOWNLOAD_TIMEOUT` | `60` | Per-read download timeout in seconds |

### 6.2 Document and RAG environment variables

These are read in `api/rag_config.py`; detailed tuning notes live in [api/RAG.md](api/RAG.md).

| Variable | Default | Purpose |
| --- | --- | --- |
| `DOCUMENTS_DIR` | `api/documents` | Stored uploaded originals (gitignored; created with private permissions on POSIX) |
| `VECTOR_DB_DIR` | `api/vectordb` | Chroma data directory when `VECTOR_BACKEND=chroma` |
| `MAX_UPLOAD_MB` | `25` | Maximum upload size in megabytes |
| `EMBEDDING_MODEL_FILE` | unset | Embedding GGUF filename inside `MODELS_DIR` for the managed embedding server |
| `EMBEDDING_BASE_URL` | unset | External OpenAI-compatible embedding server URL instead of a managed process |
| `EMBEDDING_CONTEXT` | `512` | Embedding server context window in tokens (minimum `32`) |
| `EMBEDDING_POOLING` | `mean` | Pooling mode: `none`, `mean`, `cls`, `last`, or `rank` |
| `EMBEDDING_BATCH_SIZE` | `16` | Chunks sent per `/v1/embeddings` request |
| `EMBEDDING_GPU_LAYERS` / `EMBEDDING_THREADS` | fall back to `MODEL_GPU_LAYERS` / `MODEL_THREADS` | Resource settings for the managed embedding server |
| `EMBEDDING_PORT_START` / `EMBEDDING_PORT_END` | `8200` / `8299` | Port range for the managed embedding server |
| `EMBEDDING_DOC_PREFIX` | empty | Prefix prepended to document chunks, e.g. `"search_document: "` for nomic |
| `EMBEDDING_QUERY_PREFIX` | empty | Prefix prepended to search queries, e.g. `"search_query: "` for nomic |
| `CHUNK_SIZE` | `700` | Chunk size in characters |
| `CHUNK_OVERLAP` | `100` | Chunk overlap in characters; must be smaller than `CHUNK_SIZE` |
| `RAG_TOP_K` | `5` | Excerpts retrieved per question |
| `RAG_MIN_SCORE` | `0.3` | Minimum cosine similarity score accepted for retrieval |
| `RAG_MAX_CONTEXT_CHARS` | `4000` | Cap on retrieved text injected into the chat prompt |
| `VECTOR_BACKEND` | `sqlite` | `sqlite` (normalized float32 blobs + NumPy cosine search) or `chroma` |

### 6.3 Frontend environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `VITE_API_URL` | `http://127.0.0.1:8000` | Backend base URL used by the browser client (`web/.env.local`) |

The backend allows CORS only from `http://localhost:5173` and `http://127.0.0.1:5173`. Keep the Vite dev server on port 5173 unless you also update `api/app.py`.

### 6.4 Local paths and logs

| Path | Contents | Git status |
| --- | --- | --- |
| `api/database.sqlite` (+ `-wal`, `-shm`, `.backup`) | Registry, conversations, memory, documents, chunks, vectors | Ignored |
| `api/models/` | GGUF model files | Ignored |
| `api/logs/` | `llama-<model-id>-<port>.log` and `llama-embedding-<port>.log` | Ignored |
| `api/documents/` | Uploaded document originals | Ignored (plus runtime-generated per-directory `.gitignore`) |
| `api/vectordb/` | Chroma persistence when enabled | Ignored (plus runtime-generated per-directory `.gitignore`) |
| `api/venv/` or `api/.venv/` | Python virtual environment | Ignored |
| `web/node_modules/`, `web/dist/` | Node modules and builds | Ignored |
| `api/.env`, `web/.env.local` | Local secrets/config | Ignored |

## 7. Running the Application

Activate the backend virtual environment in the terminal that runs the backend (`source api/venv/bin/activate` on macOS/Linux, `api\venv\Scripts\Activate.ps1` on Windows).

### macOS / Linux

From the repository root:

```bash
make dev
```

This starts both processes and prints:

```text
>>> Starting Offline LLM development environment
>>> Backend:  http://127.0.0.1:8000
>>> Frontend: http://localhost:5173
```

Or run them separately in two terminals:

```bash
# Terminal 1 — backend
cd api
source venv/bin/activate
python -m uvicorn app:app --reload --host 127.0.0.1 --port 8000

# Terminal 2 — frontend
cd web
npm run dev
```

### Windows (PowerShell)

Use two terminals:

```powershell
# Terminal 1 — backend
cd api
.\venv\Scripts\Activate.ps1
python -m uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

```powershell
# Terminal 2 — frontend
cd web
npm run dev
```

Expected startup behavior:

- Backend log includes `Models directory: ...` and `Uvicorn running on http://127.0.0.1:8000`, followed by `Application startup complete.`
- Vite prints a local URL `http://localhost:5173/`.
- FastAPI interactive docs are at <http://127.0.0.1:8000/docs>.

Open <http://localhost:5173> in your browser. No model is loaded automatically at startup: go to **Models** and click **Load** on the registered chat model (or `POST /api/models/{id}/load`). The backend starts a managed `llama-server`, waits for `/health`, and routes chat requests to it. The embedding server starts lazily the first time documents need embedding.

## 8. Verify the Setup

With the backend running, run these checks from the repository root.

### 8.1 Health and API

```bash
curl -s http://127.0.0.1:8000/health
```

Expected:

```json
{"status":"ok"}
```

```bash
curl -s http://127.0.0.1:8000/
```

Expected:

```json
{"message":"Offline LLM API is running"}
```

Check the chat runtime state (expect `"status": "unloaded"` before loading a model, or `"running"` with `"managed": true` after loading):

```bash
curl -s http://127.0.0.1:8000/api/models/runtime
```

Check the embedding configuration and state:

```bash
curl -s http://127.0.0.1:8000/api/rag/embedding
```

With the embedding model configured, `"configured"` should be `true`, `"configured_model"` should match `nomic-embed-text-v1.5.Q8_0`, and warnings should be empty before the first use.

### 8.2 Load the chat model and chat

In the **Models** page, click **Load** on `Qwen3.5 0.8B`. Or use the API with the model id from `GET /api/models`:

```bash
curl -s http://127.0.0.1:8000/api/models
curl -s -X POST http://127.0.0.1:8000/api/models/<model-id>/load
```

Expected after loading: `GET /api/models/runtime` reports `"status":"running"`, a port in `8081`–`8181`, and `"managed":true`.

Send a chat request:

```bash
curl -s -X POST http://127.0.0.1:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Say hello in one sentence."}],"max_tokens":64}'
```

Expected: JSON containing `content`, `model`, `usage`, `conversation_id`, and `conversation_title`. The conversation and both turns are persisted in SQLite.

### 8.3 Upload a document and test RAG

Upload this README as a test document:

```bash
curl -F "file=@README.md" http://127.0.0.1:8000/api/documents
```

Expected: HTTP `202` with a document record whose status starts as `PROCESSING`. Poll until it becomes `INDEXED`:

```bash
curl -s http://127.0.0.1:8000/api/documents
```

Retrieval-only search (starts the embedding server if needed; no chat model required):

```bash
curl -s -X POST http://127.0.0.1:8000/api/documents/search \
  -H "Content-Type: application/json" \
  -d '{"query":"How do I start the backend?","top_k":3}'
```

Expected: JSON with `query` and a `results` array of matching snippets, document names, pages, and scores. If the results are empty, see [Troubleshooting](#12-troubleshooting).

Full RAG chat (chat model must be loaded):

```bash
curl -s -X POST http://127.0.0.1:8000/api/rag/chat \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"How do I start the backend?"}],"max_tokens":128}'
```

Expected: a normal chat reply plus a `sources` array. In the Workspace UI, enable **Answer from my documents** to use the same pipeline and see inline citations.

## 9. Using the Application

The frontend has six pages:

- **Workspace** (`/workspace`) — Chat with a model selector backed by the registry, persisted settings, streaming or non-streaming replies, stop generation, per-turn regeneration, copy/download actions, and the per-turn document toggle ("Answer from my documents"). The selected model is loaded automatically before the first message. RAG replies display sources with links to document chunk previews.
- **Conversations** (`/conversations`) — Browse saved conversations (newest activity first), reopen one in the workspace, rename, or delete it. Deleting a conversation removes its messages and memory summary.
- **Documents** (`/documents`) — Upload or drag-and-drop PDF, TXT, DOCX, and Markdown files; watch status (`PROCESSING`, `INDEXED`, `ERROR`) and indexing progress (`queued`, `extracting`, `chunking`, `embedding`, `storing`); open a document to preview chunks; toggle **Use as context**; re-index individual documents or all stale documents; delete one document or clear all; see embedding configuration warnings. Uploads are deduplicated by SHA-256; changing the embedding model marks existing documents `stale` until re-indexed. Scanned/image-only PDFs have no text layer and end in `ERROR` (OCR is not implemented).
- **Models** (`/models`) — Download from Hugging Face with progress, register a local GGUF path inside `MODELS_DIR`, load, unload, and delete models. Deleting removes both the registry row and the GGUF file; loaded/starting models must be unloaded first.
- **System** (`/system`) — Live status from `GET /api/system/status`: chat runtime, embedding server, vector backend, document/model counts, process RSS, disk usage, generation busy state, retrieval settings, and in-process HTTP/chat/error telemetry. The shared sidebar panel polls the same data.
- **Settings** (`/settings`) — Temperature (`0`–`2`), top-p (`0`–`1`), sampling top-k (`1`–`100`), max tokens (`256`–`8192`, aligned with `MAX_CHAT_TOKENS`), streaming, default model, and capability-gated maintenance actions. **Clear chat history** and **Clear indexed documents** work when the backend reports them supported; **Clear local cache** stays disabled because there is no clearable disk cache (the llama.cpp prompt cache is in memory and is released when a model unloads).

### Conversation memory and context

- Chat requests use the configured model context window (for a managed runtime, the model's registered context; default `4096`).
- Before generation, `context_service.py` consolidates system prompts and counts tokens through the active `llama-server` (`/apply-template`, `/tokenize`).
- The input budget is `context_size - max_tokens - 128`. If history exceeds it, the oldest user/assistant turns are removed first while keeping the latest turn and system messages.
- When trimming occurs and the request is not a regeneration, removed turns are summarized by the local chat model and cached in `conversation_memory`, keyed to the conversation and source fingerprint. The summary is injected as reference information, not instructions.
- Summarization is best-effort; if it fails or the removed transcript is too large for the summary request, generation continues with trimmed history.
- With an externally supervised `llama-server` (no managed model context known), the backend sends the supplied messages unchanged.
- RAG excerpts are added only to the outgoing prompt; the database stores the user's original message, the assistant reply, and citation metadata, never the retrieved excerpt text as a message.

### Model and embedding logs

Managed chat server logs: `api/logs/llama-<model-id>-<port>.log`.
Managed embedding server logs: `api/logs/llama-embedding-<port>.log`.
These logs contain startup errors and the tail of `llama-server` output when startup fails.

## 10. API Reference

All endpoints are under `http://127.0.0.1:8000`. Interactive OpenAPI documentation is at `/docs`.

### Status and system

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Root status message |
| `GET` | `/health` | Health check |
| `GET` | `/api/system/capabilities` | Supported maintenance actions and reasons for unsupported ones |
| `GET` | `/api/system/status` | Real runtime, embedding, vector, document, model, process, concurrency, retrieval, and telemetry status |
| `GET` | `/api/chat/health` | Backend + llama-server health |
| `GET` | `/api/chat/models` | Legacy proxy to llama.cpp `/v1/models` |

### Models and runtime

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/models` | List registered models with runtime state |
| `POST` | `/api/models` | Register an existing GGUF inside `MODELS_DIR` (`path`, optional `name`, `context`) |
| `POST` | `/api/models/download` | Start a Hugging Face download (`repo_id`, `filename`, optional `context`); SSE progress stream |
| `GET` | `/api/models/downloads` | List download jobs |
| `GET` | `/api/models/downloads/{job_id}` | Poll one download job |
| `GET` | `/api/models/runtime` | Managed runtime snapshot plus external fallback reachability |
| `POST` | `/api/models/{model_id}/load` | Start the managed `llama-server` for this model |
| `POST` | `/api/models/{model_id}/unload` | Stop the managed server (idempotent) |
| `DELETE` | `/api/models/{model_id}` | Remove registry row and GGUF file |

### Chat and conversations

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/api/chat` | Non-streaming chat; persists conversation and turns |
| `POST` | `/api/chat/stream` | Streaming chat (SSE); persists conversation and turns |
| `GET` | `/api/chat/conversations` | List conversations, newest activity first |
| `POST` | `/api/chat/conversations` | Create a conversation (`title`, `model` optional) |
| `GET` | `/api/chat/conversations/{id}` | Conversation with ordered messages |
| `PATCH` | `/api/chat/conversations/{id}` | Rename a conversation (`title`) |
| `DELETE` | `/api/chat/conversations/{id}` | Delete conversation, messages, and memory |
| `DELETE` | `/api/chat/conversations` | Delete every conversation (clear history) |
| `POST` | `/api/chat/conversations/{id}/messages` | Append a message (`role`, `content`, optional `tokens`) |
| `GET` | `/api/chat/conversations/{id}/messages` | List a conversation's messages |

### Documents, embeddings, and RAG

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/documents` | List documents with status/progress |
| `POST` | `/api/documents` | Upload multipart `file` (`.pdf`, `.txt`, `.docx`, `.md`); indexes in background; returns `202` |
| `GET` | `/api/documents/{id}` | Document details plus chunk preview |
| `PATCH` | `/api/documents/{id}` | Enable/disable as chat context: `{"enabled": true}` |
| `POST` | `/api/documents/{id}/reindex` | Re-chunk and re-embed the stored original; returns `202` |
| `POST` | `/api/documents/reindex-stale` | Re-index every stale document; returns `202` with `reindexed`, `document_ids`, and `skipped` |
| `DELETE` | `/api/documents/{id}` | Delete document, chunks, vectors, and stored original |
| `DELETE` | `/api/documents` | Delete all documents, chunks, vectors, and stored originals |
| `POST` | `/api/documents/search` | Retrieval only (`query`, optional `top_k`, `min_score`) |
| `GET` | `/api/rag/embedding` | Embedding config, runtime state, settings, and warnings |
| `POST` | `/api/rag/embedding/load` | Start the managed embedding server now |
| `POST` | `/api/rag/embedding/unload` | Stop the embedding server |
| `POST` | `/api/rag/chat` | Chat with retrieved document context; reply adds `sources` |
| `POST` | `/api/rag/chat/stream` | Streaming RAG chat; first SSE event is `{"sources": [...]}` |

### Chat request body

```json
{
  "messages": [
    {"role": "user", "content": "Hello!"}
  ],
  "temperature": 0.2,
  "top_p": 0.9,
  "max_tokens": 512,
  "sampling_top_k": 40,
  "model_id": "optional-registered-model-id",
  "conversation_id": "optional-existing-conversation-id",
  "persist_user_message": true,
  "replace_assistant_index": null
}
```

- `temperature` (`0`–`2`), `top_p` (`0`–`1`), `max_tokens` (`1`–`MAX_CHAT_TOKENS`), and `sampling_top_k` (`1`–`100`) are forwarded to llama.cpp.
- `model_id`, when provided, must match the model currently loaded by the managed runtime; otherwise the API returns `409`.
- `conversation_id` appends to an existing conversation; omit it to create a new one. Responses include `conversation_id` and `conversation_title`.
- `persist_user_message` defaults to `true`. Set it to `false` when regenerating so the user prompt is not duplicated.
- `replace_assistant_index` is the 0-based ordinal of the assistant answer to regenerate; an out-of-range index returns `404`. The backend updates that row in place and skips memory summarization for regeneration.
- `/api/rag/chat` and `/api/rag/chat/stream` accept all of the above plus `top_k` (`1`–`20`, default `RAG_TOP_K`). Retrieved excerpts are injected as a numbered-citation system context; replies include `sources` entries with snippet, document name/id, page, chunk index, and score.
- If another generation is active, chat/RAG endpoints return `409` with `Retry-After: 1`. RAG acquires the generation lock before retrieval, so a busy server rejects without spending an embedding call.

### Chat response example

```json
{
  "content": "Hello! How can I help you today?",
  "model": "/.../Qwen3.5-0.8B-Q8_0.gguf",
  "usage": {
    "prompt_tokens": 15,
    "completion_tokens": 23,
    "total_tokens": 38
  },
  "conversation_id": "9b2f...",
  "conversation_title": "Hello!"
}
```

### Common status codes

- `400` — validation error, invalid model path/GGUF file, invalid document/query, bad download request.
- `404` — model, download job, conversation, assistant message index, or document not found.
- `409` — duplicate model/download/document, model already loaded or starting/stopping, selected model mismatch, or generation busy (`Retry-After: 1`).
- `413` — upload exceeds `MAX_UPLOAD_MB`.
- `503` — `llama-server` unavailable, embedding server not configured/unreachable, or generation upstream error.
- `502` — llama.cpp returned an HTTP error during generation.

## 11. Testing and CI

The unit suites use temporary databases/directories and disable `llama-server`, so they need no models or running servers.

### Backend tests

macOS / Linux:

```bash
python3 api/tests/check_test_discovery.py
python3 -m unittest discover -s api/tests -v
```

Windows (with the backend venv activated):

```powershell
python api\tests\check_test_discovery.py
python -m unittest discover -s api\tests -v
```

The discovery script fails if a `test_*.py` file contains no discoverable `unittest` tests. At the time of writing the suite discovers 159 tests and the run ends with `OK (skipped=6)`.

### Frontend tests and checks

```bash
cd web
npx tsc --noEmit
npm run lint
npm test
npm run build
```

At the time of writing: `npm test` reports 7 test files and 50 passing tests; typecheck and lint complete cleanly; the production build succeeds. `make typecheck`, `make lint`, and `make build` wrap these from the repository root.

### Run everything

```bash
make test            # backend discovery + unittest, then frontend Vitest
make test-backend
make test-frontend
```

### Manual integration scripts

`api/integration_tests/` contains scripts that exercise context management, memory, and concurrency against a real externally running `llama-server` with a loaded model. They point the database and RAG storage at temporary directories and skip with a `SKIP:` message when no server is reachable. They are not part of `make test` or CI. Run from the repository root:

```bash
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_context_manager.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_context_integration.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_long_memory.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_memory_service.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_memory_integration.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_concurrency.py
```

See [api/integration_tests/README.md](api/integration_tests/README.md) for details.

### Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main`, pull requests, and manual dispatch:

- **Backend**: Python 3.13, installs `api/requirements.txt`, runs `api/tests/check_test_discovery.py`, runs `python -m unittest discover -s api/tests -v`, and verifies `api/database.sqlite` was not created by tests.
- **Frontend**: Node 22, runs `npm ci --legacy-peer-deps`, typecheck, lint, unit tests, and production build.

## 12. Troubleshooting

1. **Backend connection refused in the browser** — confirm the backend is running on `127.0.0.1:8000` (`curl http://127.0.0.1:8000/health`), `web/.env.local` points at the same URL, and restart Vite after changing `VITE_API_URL`. The backend CORS config only allows the Vite dev origin on port 5173.
2. **`llama-server binary not found`** — install `llama.cpp` (`brew install llama.cpp`, `winget install llama.cpp`, or build from source), confirm `llama-server --version` works in the same shell/process environment, or set `LLAMA_SERVER_BIN` to the absolute binary path in `api/.env`. Restart the backend after editing `.env`.
3. **`llama-server did not become ready` / model load times out** — inspect `api/logs/llama-<model-id>-<port>.log` (or `llama-embedding-<port>.log`). Check the model is a valid GGUF file, lower the registered context window, raise `MODEL_LOAD_TIMEOUT`, or adjust `MODEL_GPU_LAYERS` / `MODEL_THREADS` for your hardware. Ensure a model of that size fits in available memory.
4. **Ports unavailable** — managed chat uses `MODEL_PORT_START`–`MODEL_PORT_END` (`8081`–`8181`) and embeddings use `EMBEDDING_PORT_START`–`EMBEDDING_PORT_END` (`8200`–`8299`). Free a port or change the ranges in `api/.env`; restart the backend.
5. **Windows `Activate.ps1` is blocked** — run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in the PowerShell window before activating, or use `venv\Scripts\activate.bat` in Command Prompt.
6. **`npm install` fails with peer dependency errors** — use `npm install --legacy-peer-deps` (or `npm ci --legacy-peer-deps`), matching CI.
7. **Empty or truncated assistant replies** — reasoning-capable models can spend the token budget thinking. Keep `MODEL_REASONING=off` (the default) or raise `max_tokens` in Settings/requests; also check that the model downloaded completely and is valid.
8. **`409 Model already loaded` / selected model not loaded** — unload the currently loaded model before loading another, or choose the loaded model in the workspace. Models being started/stopped also return `409`; retry shortly.
9. **`409` with `Retry-After: 1` during chat** — only one generation runs at a time. Wait for the active stream/request to finish; do not start parallel generations.
10. **Model path rejected** — model paths must resolve inside `MODELS_DIR` (`api/models` by default). Use a path relative to that directory or an absolute path contained within it; `..` traversal and symlink escapes are rejected.
11. **Documents cannot be indexed / no embedding model configured** — put the embedding GGUF in `api/models/`, set `EMBEDDING_MODEL_FILE` (or `EMBEDDING_BASE_URL`) in `api/.env`, restart the backend, and check `GET /api/rag/embedding` for configuration errors, warnings, and server state. Verify `EMBEDDING_POOLING=mean` and the nomic task prefixes in `.env`.
12. **Embedding startup fails** — confirm `llama-server --version` reports a build with `--embeddings` and `--pooling` support, check `api/logs/llama-embedding-<port>.log`, and confirm the file configured by `EMBEDDING_MODEL_FILE` exists in `api/models/`.
13. **RAG returns no excerpts** — call `POST /api/documents/search` with the same query, check that documents are `INDEXED` and enabled, lower `RAG_MIN_SCORE` temporarily (for example `0.2`) to test scoring, and re-index documents marked `stale` after changing embedding models. Also check chunk-size warnings from `GET /api/rag/embedding`.
14. **Chunks rejected or too large warning** — lower `CHUNK_SIZE` or raise `EMBEDDING_CONTEXT`. Keep `CHUNK_SIZE` comfortably below about 3 × `EMBEDDING_CONTEXT` tokens and ensure `CHUNK_OVERLAP < CHUNK_SIZE`.
15. **Scanned PDF ends in `ERROR`** — PDFs without a text layer are not OCR'd and cannot be indexed. Use a text-based PDF, TXT, MD, or DOCX.
16. **Conversation not restored after reload** — confirm the backend is using the same `DATABASE_URL`; the workspace restores by `/workspace?conversation=<id>`. Clearing chat history deletes conversations and memory permanently.
17. **Old data after changing `.env`** — backend variables are read at startup/import time. Fully stop and restart `uvicorn`; Vite variables require restarting `npm run dev`.
18. **Reset local state** — stop the backend, then remove `api/database.sqlite` (plus `-wal`, `-shm` sidecars) and, if desired, `api/documents/` and `api/vectordb/`. Restart the backend to recreate empty tables and directories. This is destructive; prefer the Settings/Documents UI clear actions when possible.

## 13. Security and Privacy

- **Local-only by design** — the frontend and API bind to `localhost`/`127.0.0.1`; the backend starts `llama-server` on loopback ports. Normal chat, document processing, embeddings, retrieval, and settings stay on the machine.
- **Network access is explicit** — the backend contacts Hugging Face (or `HF_ENDPOINT`) only when you start a model download. No cloud AI APIs, accounts, API keys, analytics, or remote telemetry are used.
- **No authentication or TLS** — this is a single-user local development application. Do not bind Uvicorn/Vite to a public interface (`0.0.0.0`) or expose them to untrusted networks; anyone who can reach the API can read/write conversations and documents and manage models.
- **Model file safety** — registry paths are resolved and constrained to `MODELS_DIR` (blocking traversal and symlink escapes); files must have `.gguf` extension and valid GGUF magic bytes; duplicate registrations/downloads are rejected.
- **Upload safety** — only `.pdf`, `.txt`, `.md`, and `.docx` are accepted; upload size is capped by `MAX_UPLOAD_MB` (default 25 MB); uploads are deduplicated by SHA-256 and stored under `DOCUMENTS_DIR`.
- **Private local storage permissions** — on POSIX, `DOCUMENTS_DIR` and `VECTOR_DB_DIR` are created with `0700` permissions and stored originals with `0600`; each directory also receives a `.gitignore` containing `*` so document/vector data is not accidentally committed. On Windows, normal inheritable folder ACLs apply.
- **Data at rest is unencrypted** — conversations, messages, summaries, uploaded originals, chunks, and embeddings live in SQLite and local directories. Protect/encrypt your disk and backups accordingly; backups copy sensitive local data.
- **Prompt-injection caution** — retrieved document excerpts are inserted into the model prompt as reference material. Treat untrusted documents accordingly; the model may still follow instructions embedded in them.
- **Deletion behavior** — deleting a document removes its stored original, chunks, and vectors; deleting a conversation removes its messages and memory summary; clearing documents/history is gated by backend-reported capabilities.

## 14. Repository Maintenance

### Project structure

```text
offline-llm/
├── api/                          # Python FastAPI backend
│   ├── app.py                    # FastAPI app, CORS, lifespan, telemetry middleware
│   ├── config.py                 # Core environment-driven settings
│   ├── models.py                 # SQLAlchemy models, sessions, SQLite config, init_db
│   ├── migrations.py             # Versioned SQLite schema migrations
│   ├── conversations.py          # Conversation/message persistence helpers
│   ├── chat_service.py           # Streaming generation + assistant persistence
│   ├── context_manager.py        # Token counting and history trimming
│   ├── context_service.py        # Prompt assembly + memory injection
│   ├── memory_service.py         # Rolling conversation summaries
│   ├── concurrency_manager.py    # Single-generation lock (409 on overlap)
│   ├── prompt_templates.py       # System/default prompt handling
│   ├── request_validation.py     # Chat message validation
│   ├── registry.py               # GGUF validation, registration, serialization
│   ├── downloads.py              # Hugging Face download jobs + SSE progress
│   ├── runtime.py                # Managed chat llama-server lifecycle
│   ├── llama_client.py           # Async client for llama.cpp API
│   ├── telemetry.py              # In-process request/chat/error telemetry
│   ├── rag_config.py             # Document / embedding / retrieval settings
│   ├── documents.py              # Upload, extraction, indexing, deletion
│   ├── extraction.py             # PDF/DOCX/TXT/MD text extraction
│   ├── chunking.py               # Recursive overlapping text chunks
│   ├── embeddings.py             # Embedding client + task prefixes
│   ├── embedding_server.py       # Managed embedding llama-server lifecycle
│   ├── rag.py                    # Retrieval, context injection, source payloads
│   ├── vector_store.py           # SQLite/NumPy or Chroma vector backends
│   ├── rag_models.py             # Document, chunk, and vector tables
│   ├── routes/                   # chat, models, system, documents/RAG routes
│   ├── tests/                    # unittest suite + discovery check
│   ├── integration_tests/        # Manual real-server scripts (see its README)
│   ├── model_adapters/           # Model-specific adapters/helpers
│   ├── models/                   # GGUF files (ignored)
│   ├── documents/                # Uploaded originals (ignored)
│   ├── vectordb/                 # Chroma data when enabled (ignored)
│   ├── logs/                     # Managed llama-server logs (ignored)
│   ├── RAG.md                    # Detailed RAG setup, tuning, and limitations
│   ├── requirements.txt          # Pinned Python dependencies
│   ├── requirements-chroma.txt   # Optional Chroma backend
│   └── .env.example              # Backend environment template
├── web/                          # React TypeScript frontend
│   ├── src/
│   │   ├── components/           # UI, layout, chat components
│   │   ├── pages/                # Workspace, Conversations, Documents, Models, System, Settings
│   │   ├── store/                # Persisted settings store
│   │   ├── lib/api.ts            # Typed backend client
│   │   ├── types.ts              # Shared TypeScript interfaces
│   │   └── test/                 # Test setup/helpers
│   ├── package.json              # Dependencies and scripts
│   ├── vite.config.ts            # Vite config (port 5173)
│   ├── vitest.config.ts          # Vitest config (jsdom)
│   ├── tailwind.config.ts        # Tailwind config
│   └── .env.example              # Frontend environment template
├── .github/workflows/ci.yml      # GitHub Actions CI
├── Makefile                      # make dev/test/typecheck/lint/build
├── .gitignore                    # Ignores secrets, envs, models, DBs, local data, deps
└── README.md
```

### Keeping the repository clean

- Never commit `api/.env`, `web/.env.local`, GGUF files, `api/database.sqlite*`, `api/logs/`, `api/documents/`, `api/vectordb/`, virtualenvs, or `web/node_modules/`. The root `.gitignore` covers these, and runtime storage directories also create their own `.gitignore`.
- Keep `api/.env.example` and `web/.env.example` in sync with defaults and new variables. Document new endpoints/settings in this README and, for RAG details, in [api/RAG.md](api/RAG.md).
- Update pinned versions in `api/requirements.txt` (and `api/requirements-chroma.txt` for Chroma) and `web/package.json`/`package-lock.json` deliberately, then re-run the backend, frontend, and build checks.
- For schema changes, add a migration in `api/migrations.py`; startup applies migrations automatically. Avoid manual schema changes to `api/database.sqlite` so existing installations upgrade consistently.
- Use the Settings page or the delete/clear endpoints to remove user data; use git commands only for tracked source/doc files. For a full local reset, stop the backend and remove runtime storage as described in [Troubleshooting](#12-troubleshooting).
- Before opening a pull request, run `make test`, `make lint`, and `make build` (or the platform-specific commands in [Testing and CI](#11-testing-and-ci)) and confirm `git status` does not include runtime data or secrets.

## License

This project is licensed under the MIT License.
