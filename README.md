# Offline LLM

A private, local intelligence platform that runs entirely on your device. No cloud APIs, no external services — all AI processing happens locally.

## Overview

Offline LLM is a full-stack application for interacting with local language models through a web interface. It connects to a `llama.cpp` inference server, provides a persistent chat workspace with conversation memory, manages a registry of GGUF models (including downloads from Hugging Face), indexes local documents for retrieval-augmented generation (RAG), and monitors the runtime.

The entire stack is designed for privacy: prompts, uploaded documents, embeddings, and conversations never leave your machine.

## Technology Stack

| Layer | Technology | Purpose |
|------|-----------|---------|
| **UI** | React 19, TypeScript, Vite | SPA, type safety, fast dev server |
| **Styling** | Tailwind CSS 3, PostCSS, Autoprefixer | Utility-first styling with custom editorial design |
| **Routing** | react-router-dom 6 | Client-side routing for 6 pages |
| **Backend** | FastAPI 0.162, Python 3.13 | REST API, request validation, OpenAPI docs |
| **Persistence** | SQLAlchemy 2.1 + SQLite | Conversations, memory summaries, model registry, documents, chunks |
| **Inference** | llama.cpp, GGUF models | Local chat and embedding inference via OpenAI-compatible APIs |
| **Documents / RAG** | pypdf, python-docx, numpy, optional Chroma | Text extraction, chunking, embeddings, vector search |
| **HTTP** | httpx (async) | Async HTTP client for backend communication |
| **Validation** | Pydantic 2.12 | Request body validation |
| **Testing** | unittest, Vitest, Testing Library | Backend and frontend test suites |

## Repository Structure

```
offline-llm/
├── api/                    # Python FastAPI backend
│   ├── app.py              # FastAPI app, CORS, lifespan cleanup
│   ├── config.py           # Environment-driven settings
│   ├── models.py           # SQLAlchemy tables, sessions, index migration
│   ├── conversations.py    # Conversation/message persistence helpers
│   ├── chat_service.py     # Streaming generation + assistant persistence
│   ├── context_manager.py  # Token counting and history trimming
│   ├── context_service.py  # Context assembly + memory injection
│   ├── memory_service.py   # Rolling conversation summaries
│   ├── registry.py         # GGUF validation, registration, serialization
│   ├── downloads.py        # Hugging Face download jobs + SSE progress
│   ├── runtime.py          # Managed llama-server lifecycle
│   ├── llama_client.py     # Async client for llama.cpp API
│   ├── rag_config.py       # Document / embedding / retrieval settings
│   ├── documents.py        # Upload, extraction, indexing, deletion
│   ├── chunking.py         # Recursive overlapping text chunks
│   ├── embeddings.py       # Embedding client + task prefixes
│   ├── embedding_server.py # Managed embedding llama-server lifecycle
│   ├── rag.py              # Retrieval, context injection, source payloads
│   ├── vector_store.py     # SQLite/numpy or Chroma vector backends
│   ├── rag_models.py       # Document, chunk, and vector tables
│   ├── routes/             # chat, model, system, and document/RAG routes
│   ├── tests/              # unittest suite
│   ├── models/             # Downloaded/registered GGUF files (gitignored)
│   ├── documents/          # Uploaded document originals (gitignored)
│   ├── vectordb/           # Chroma data when enabled (gitignored)
│   ├── logs/               # Managed llama-server logs (gitignored)
│   ├── RAG.md              # Detailed document/RAG setup and tuning notes
│   ├── requirements.txt    # Python dependencies
│   ├── requirements-chroma.txt # Optional Chroma backend
│   └── .env.example        # Environment variable template
├── web/                    # React TypeScript frontend
│   ├── src/
│   │   ├── components/     # Reusable UI components
│   │   ├── pages/          # Page components (6 views)
│   │   ├── store/          # Shared persisted settings store
│   │   ├── lib/api.ts      # Typed backend client
│   │   ├── types.ts        # Shared TypeScript interfaces
│   │   └── vite-env.d.ts   # Vite type declarations
│   ├── package.json        # Dependencies and scripts
│   ├── vite.config.ts      # Vite config (port 5173)
│   ├── vitest.config.ts    # Vitest config (jsdom)
│   └── tailwind.config.ts  # Tailwind config
├── .github/workflows/      # GitHub Actions CI
├── Makefile                # `make dev`, `make test`, `make lint`, `make build`
└── README.md
```

## Prerequisites

- [Python 3.11+](https://www.python.org/downloads/) (3.13 tested)
- [Node.js 20+](https://nodejs.org/) and npm (22 tested)
- [`llama-server`](https://github.com/ggerganov/llama.cpp) on `PATH`
  (`brew install llama.cpp`)
- A GGUF chat model file, or network access to Hugging Face
- Optionally, a GGUF embedding model (for example `nomic-embed-text-v1.5.Q8_0.gguf`)
  to enable local document indexing and RAG chat

You do **not** need to start `llama-server` yourself — the backend can manage it,
including a separate embedding server when documents are used.

## Installation

```bash
git clone <repository-url>
cd offline-llm

# Backend
cd api
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Frontend
cd ../web
# eslint-plugin-react does not declare ESLint 10 support yet, so the existing
# lockfile requires legacy peer resolution.
npm install --legacy-peer-deps
```

## Configuration

```bash
cp api/.env.example api/.env
cp web/.env.example web/.env.local   # optional
```

Every backend setting has a default; see `api/.env.example` for the full list.
The most relevant core settings:

| Variable | Default | Purpose |
|----------|---------|---------|
| `MODELS_DIR` | `api/models` | Where GGUF files are stored |
| `MODEL_LOG_DIR` | `api/logs` | Managed server logs |
| `DATABASE_URL` | `sqlite:///api/database.sqlite` | Registry, conversations, memory, documents |
| `LLAMA_SERVER_BIN` | `llama-server` | Binary for managed instances |
| `MODEL_PORT_START` / `MODEL_PORT_END` | `8081` / `8181` | Port scan range |
| `MODEL_LOAD_TIMEOUT` | `180` | Seconds to wait for readiness |
| `MODEL_GPU_LAYERS` / `MODEL_THREADS` | unset | Optional llama-server tuning |
| `MODEL_REASONING` | `off` | `on` / `off` / `auto` |
| `MAX_CHAT_TOKENS` | `8192` | Upper bound for `max_tokens` |
| `LLAMA_BASE_URL` | `http://127.0.0.1:8080` | External server fallback |
| `HF_ENDPOINT` | `https://huggingface.co` | Hugging Face mirror/endpoint |
| `DOWNLOAD_CHUNK_SIZE` / `DOWNLOAD_TIMEOUT` | `1048576` / `60` | Download streaming controls |

Document/RAG settings live in `api/rag_config.py` and are documented in depth in
`api/RAG.md`:

| Variable | Default | Purpose |
|----------|---------|---------|
| `EMBEDDING_MODEL_FILE` | unset | GGUF embedding model filename inside `MODELS_DIR` |
| `EMBEDDING_BASE_URL` | unset | Use an externally run embedding server instead |
| `EMBEDDING_CONTEXT` | `512` | Embedding server context window in tokens |
| `EMBEDDING_POOLING` | `mean` | `none`, `mean`, `cls`, `last`, or `rank` |
| `EMBEDDING_BATCH_SIZE` | `16` | Chunks per `/v1/embeddings` request |
| `EMBEDDING_GPU_LAYERS` / `EMBEDDING_THREADS` | falls back to model settings | Embedding server resources |
| `EMBEDDING_PORT_START` / `EMBEDDING_PORT_END` | `8200` / `8299` | Embedding server port range |
| `EMBEDDING_DOC_PREFIX` / `EMBEDDING_QUERY_PREFIX` | empty | Task prefixes (e.g. nomic) |
| `DOCUMENTS_DIR` | `api/documents` | Uploaded originals (git-ignored) |
| `VECTOR_DB_DIR` | `api/vectordb` | Chroma data directory (git-ignored) |
| `MAX_UPLOAD_MB` | `25` | Upload size limit |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `700` / `100` | Characters per chunk / overlap |
| `RAG_TOP_K` | `5` | Excerpts retrieved per question |
| `RAG_MIN_SCORE` | `0.3` | Minimum cosine similarity score |
| `RAG_MAX_CONTEXT_CHARS` | `4000` | Cap on retrieved text injected into prompt |
| `VECTOR_BACKEND` | `sqlite` | `sqlite` (numpy search) or `chroma` |

To use Chroma, install `pip install -r api/requirements-chroma.txt` and set
`VECTOR_BACKEND=chroma`.

Frontend: `VITE_API_URL` (default `http://127.0.0.1:8000`).

## Running

```bash
make dev
```

This starts:

- Frontend: <http://localhost:5173>
- Backend API: <http://127.0.0.1:8000> (OpenAPI at `/docs`)

Or run them separately:

```bash
# Backend
cd api && python3 -m uvicorn app:app --reload --host 127.0.0.1 --port 8000

# Frontend
cd web && npm run dev
```

Then open the **Models** page, download or register a GGUF file, and click
**Load**. The backend starts a managed `llama-server` on a free port and chat
uses it automatically.

## Model Lifecycle

- **Registry** — models persist in SQLite across restarts with `id`, `name`,
  `path`, `quant`, `size`, `context`, and `created_at`.
- **Downloads** — fetch a single GGUF from a Hugging Face repo. Progress is
  streamed as Server-Sent Events with real byte counts. Files are validated
  (`GGUF` magic) and registered automatically.
- **Runtime** — one managed `llama-server` at a time. The backend allocates a
  free port, waits for `/health`, tracks PID/port/status, and terminates the
  process group on unload or shutdown.
- **Deletion** — removes both the registry row and the GGUF file. Loaded models
  must be unloaded first.
- **Safety** — only paths inside `MODELS_DIR` are accepted (traversal and
  symlink escapes rejected); duplicate registrations and downloads return 409.

## Documents and RAG (Local Knowledge Base)

The document pipeline is fully local and has two stages:

1. **Ingestion** — upload PDF, DOCX, TXT, or Markdown files through
   `POST /api/documents`. Files are stored under `DOCUMENTS_DIR`, text is
   extracted (`pypdf` for PDFs, `python-docx` for DOCX, plain decoding for
   TXT/MD), split into overlapping chunks (`CHUNK_SIZE` / `CHUNK_OVERLAP`),
   embedded with the configured embedding model, and saved to the vector store.
   Indexing runs in the background, so uploads return `202` with status
   `PROCESSING`; documents end as `INDEXED` or `ERROR` (with an error message).
2. **Retrieval and chat** — when a chat request uses documents
   (`POST /api/rag/chat` or `/api/rag/chat/stream`, or the workspace's
   "Answer from my documents" toggle), the latest user message is embedded,
   the vector store returns the top-k enabled/indexed chunks above
   `RAG_MIN_SCORE`, and the excerpts are injected as a system message with
   numbered citations `[1]`, `[2]`, ... The model is instructed to cite
   excerpts and to say when the documents do not contain the answer. Retrieved
   text is never stored in the conversation database; only the user's original
   message and the assistant reply are persisted. Replies include a `sources`
   list (snippet, document name, page, score); streaming sends a `sources` SSE
   event before content.

Document management endpoints support listing, chunk preview, enabling or
disabling a document for context, re-indexing, deleting one document (which
removes its stored file, chunks, and vectors), clearing all documents, and
bulk re-indexing every stale document. Indexing progress reports its current
stage (`queued`, `extracting`, `chunking`, `embedding`, `storing`); the
Documents page polls while work is in progress. Changing the embedding model
marks existing documents `stale`; stale documents are skipped by retrieval
until re-indexed. Uploaded files are deduplicated by SHA-256. On POSIX,
document/vector directories are created `0700` and stored originals `0600`.
Scanned/image-only PDFs have no text layer and end in `ERROR` (OCR is not
supported; reranking is also not implemented).

**Embedding model setup.** Put a GGUF embedding model in `api/models/` (for
example `nomic-embed-text-v1.5.Q8_0.gguf`) and set in `api/.env`:

```dotenv
EMBEDDING_MODEL_FILE=nomic-embed-text-v1.5.Q8_0.gguf
# nomic models need these task prefixes; keep the quotes to preserve the space:
EMBEDDING_DOC_PREFIX="search_document: "
EMBEDDING_QUERY_PREFIX="search_query: "
```

The backend lazily starts a second managed `llama-server` for embeddings on
`EMBEDDING_PORT_START`–`EMBEDDING_PORT_END` (default `8200`–`8299`), separate
from the chat model's port range and lifecycle. Alternatively set
`EMBEDDING_BASE_URL` to use your own OpenAI-compatible embedding server and no
managed embedding process is started. If neither is configured, documents
cannot be indexed and the Documents page shows a warning. See `api/RAG.md` for
tuning notes (`RAG_MIN_SCORE`, chunk size vs. `EMBEDDING_CONTEXT`, search-only
testing, and vector backend choices).

The default vector backend is `sqlite`: chunk vectors are stored as normalized
float32 blobs in SQLite and searched with numpy cosine similarity. Set
`VECTOR_BACKEND=chroma` after installing `requirements-chroma.txt` to use
Chroma instead (persisted under `VECTOR_DB_DIR`).

## Memory and Context Behavior

Chat requests use the loaded model's configured context window
(`model_context` from the managed runtime). Before calling llama.cpp, the
backend builds the prompt in `context_service.py`:

- System prompts are consolidated with the default assistant prompt; existing
  system messages are preserved.
- Token counts come from the active llama-server's `/apply-template` and
  `/tokenize` endpoints.
- The input budget is `context_size - max_tokens - 128` (safety margin). If the
  conversation exceeds it, the oldest user/assistant turns are removed first,
  always keeping the latest turn and any system messages.
- When trimming occurs (and this is not a regeneration), the removed
  user/assistant messages are summarized by the local chat model and stored in
  the `conversation_memory` table keyed by conversation. The cached summary is
  reused while its source fingerprint is unchanged; it is injected into the
  prompt as reference information, not instructions.
- Memory summarization is best-effort: if the transcript is too large for the
  summary request or the summarization call fails, generation continues with
  the trimmed history instead of failing the chat request.
- With an externally supervised `llama-server` (no managed model context
  known), the backend sends the supplied messages unchanged.
- Deleting a conversation deletes its memory row; clearing chat history clears
  all conversation memory as well.

The workspace also supports optional RAG context per turn via the documents
toggle. RAG context is added only to the outgoing prompt; conversation memory
and persisted messages stay independent of retrieved document text.

## Conversations and Settings

Conversations and messages are persisted in SQLite. The workspace creates a
conversation before the first turn, restores it from
`/workspace?conversation=<id>` after a reload, and can delete or rename saved
conversations from the **Conversations** page.

Regeneration targets the answer whose **Regenerate** button was clicked. The
client sends `replace_assistant_index`, the 0-based ordinal of that answer among
the conversation's assistant messages, and the backend updates that row in place
so surrounding turns and their order are preserved.

Settings are stored in one shared, persisted store (`web/src/store/settingsStore.ts`)
used by both the Settings page and the chat workspace. Values survive a browser
reload and are applied to the next request:

- temperature (`0–2`)
- top-p (`0–1`)
- maximum tokens (`256–8192`, aligned with the backend `MAX_CHAT_TOKENS`)
- streaming on/off (selects `/api/chat/stream` or `/api/chat`)
- default model
- document context toggle in the Workspace ("Answer from my documents", which
  selects `/api/rag/chat` or `/api/rag/chat/stream`; persisted as `useDocuments`)

The Settings page also exposes maintenance actions. Only capabilities the
backend reports as supported are enabled: **Clear chat history** deletes all
conversations/messages/memory via `DELETE /api/chat/conversations`, and
**Clear indexed documents** deletes all documents, chunks, vectors, and stored
originals via `DELETE /api/documents`. **Clear local cache** remains
capability-gated and disabled because the backend has no clearable disk cache
(llama.cpp's prompt cache is in memory and released when a model unloads).
`GET /api/system/status` reports the real runtime, embedding server, vector
backend, document/model counts, process RSS, disk usage, generation busy state,
active retrieval settings, and per-process HTTP request telemetry (latency,
request/chat/error counts); the System page and sidebar panel poll it instead
of showing mock metrics.

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Root status message |
| `GET` | `/health` | Health check |
| `GET` | `/api/models` | List registered models |
| `POST` | `/api/models` | Register an existing GGUF file |
| `POST` | `/api/models/download` | Download from Hugging Face (SSE progress) |
| `GET` | `/api/models/downloads` | List download jobs |
| `GET` | `/api/models/downloads/{id}` | Poll a download job |
| `GET` | `/api/models/runtime` | Managed runtime status |
| `POST` | `/api/models/{id}/load` | Start managed llama-server |
| `POST` | `/api/models/{id}/unload` | Stop managed llama-server |
| `DELETE` | `/api/models/{id}` | Remove model + file |
| `POST` | `/api/chat` | Non-streaming chat (persists both turns) |
| `POST` | `/api/chat/stream` | Streaming chat (SSE; persists both turns) |
| `GET` | `/api/chat/health` | Backend + llama-server health |
| `GET` | `/api/chat/models` | Legacy proxy to llama.cpp `/v1/models` |
| `GET` | `/api/chat/conversations` | List conversations (newest activity first) |
| `POST` | `/api/chat/conversations` | Create a conversation |
| `GET` | `/api/chat/conversations/{id}` | Conversation with ordered messages |
| `PATCH` | `/api/chat/conversations/{id}` | Rename a conversation |
| `DELETE` | `/api/chat/conversations/{id}` | Delete a conversation + messages |
| `DELETE` | `/api/chat/conversations` | Delete every conversation (clear history) |
| `POST` | `/api/chat/conversations/{id}/messages` | Append a message |
| `GET` | `/api/chat/conversations/{id}/messages` | List a conversation's messages |
| `GET` | `/api/system/capabilities` | Supported maintenance actions |
| `GET` | `/api/system/status` | Real runtime, embedding, vector, document, model, process, and telemetry status |
| `GET` | `/api/documents` | List documents with indexing status and progress |
| `POST` | `/api/documents` | Upload a file (multipart `file`); indexes in background |
| `GET` | `/api/documents/{id}` | Document details + chunk preview |
| `PATCH` | `/api/documents/{id}` | Enable/disable document as chat context |
| `POST` | `/api/documents/{id}/reindex` | Re-chunk and re-embed the stored original |
| `POST` | `/api/documents/reindex-stale` | Re-index every document from a previous embedding model |
| `DELETE` | `/api/documents/{id}` | Delete document, chunks, vectors, and stored file |
| `DELETE` | `/api/documents` | Delete every document, chunk, and vector |
| `POST` | `/api/documents/search` | Retrieval-only search (no chat model needed) |
| `GET` | `/api/rag/embedding` | Embedding config, runtime state, and warnings |
| `POST` | `/api/rag/embedding/load` | Start the managed embedding server now |
| `POST` | `/api/rag/embedding/unload` | Stop the embedding server |
| `POST` | `/api/rag/chat` | Chat with retrieved document context; adds `sources` |
| `POST` | `/api/rag/chat/stream` | Streaming RAG chat (SSE; first event is `sources`) |

### Chat request

```json
{
  "messages": [
    {"role": "user", "content": "Hello!"}
  ],
  "temperature": 0.2,
  "top_p": 0.9,
  "max_tokens": 512,
  "model_id": "optional-registered-model-id",
  "conversation_id": "optional-existing-conversation-id",
  "persist_user_message": true,
  "replace_assistant_index": null
}
```

- `temperature`, `top_p`, and `max_tokens` are forwarded to llama.cpp.
- `model_id` must match the model currently loaded by the managed runtime when
  one is active; otherwise the API returns `409`.
- `conversation_id` appends the turn to an existing conversation. Omit it to
  create a new conversation; the response includes `conversation_id` and
  `conversation_title`.
- `persist_user_message` defaults to `true`. Set it to `false` when regenerating
  so the existing user prompt is not duplicated.
- `replace_assistant_index` is the 0-based ordinal of the assistant answer to
  regenerate. The backend updates that message in place; an out-of-range index
  returns `404`.
- Only one generation runs at a time. Busy chat and RAG requests return `409`
  with `Retry-After: 1` rather than queueing; RAG acquires the generation lock
  before retrieval, so a busy server rejects the request without spending an
  embedding call.

### Chat response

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

## Frontend Pages

- **Workspace** (`/workspace`) — Chat with a registry-backed model selector,
  persisted settings, streaming or non-streaming responses, per-turn
  regeneration, optional document-context retrieval ("Answer from my
  documents"), and citation/source display on RAG replies. The selected model
  is loaded automatically before the first message.
- **Conversations** (`/conversations`) — Saved conversation browser with reload,
  rename, and delete.
- **Documents** (`/documents`) — Real backend-backed local knowledge base:
  upload/drag-and-drop files (PDF/TXT/DOCX/MD), view embedding status and
  configuration warnings, live indexing stage/progress, stale-document count
  with bulk re-index, clear-all with confirmation, open a document to preview
  chunks (also linked from chat citations), toggle "Use as context", re-index,
  delete individual documents, and handle processing/error/stale states.
- **Models** (`/models`) — Download, register, load, unload, and delete GGUF models.
- **System** (`/system`) — Live runtime, embedding, vector, model storage,
  process, telemetry, and retrieval-setting status from `/api/system/status`.
- **Settings** (`/settings`) — Persisted inference settings, default model, and
  capability-gated maintenance actions (clear chat history, clear indexed
  documents).

## Development

### Frontend

```bash
cd web
npm run dev        # Vite dev server on :5173
npm run build      # Type check + production build
npm run lint       # ESLint
npm test           # Vitest (jsdom + Testing Library)
npx tsc --noEmit   # Type check only
```

### Backend

```bash
cd api
python3 -m uvicorn app:app --reload  # FastAPI on :8000
```

### Tests

```bash
make test            # Backend + frontend suites
make test-backend    # test discovery check + unittest suite
make test-frontend   # cd web && npm test
```

Manual integration scripts that talk to a real, running `llama-server` live
in `api/integration_tests/` (see its README). They point the database and RAG
storage at temporary directories, skip cleanly when no server is reachable,
and are not part of `make test` or CI.

Other useful targets: `make typecheck`, `make lint`, `make build`.

### Continuous integration

`.github/workflows/ci.yml` runs two jobs on push, pull request, and manual
dispatch:

- **Backend** — installs `api/requirements.txt`, verifies every `test_*.py` file
  has discoverable unittest tests (`api/tests/check_test_discovery.py`), and
  runs the unittest suite against a temporary database and RAG storage. The
  test bootstrap disables `llama-server`, so CI needs no model or inference
  service, and a final check ensures `api/database.sqlite` was not created.
- **Frontend** — `npm ci --legacy-peer-deps`, then type check, lint, Vitest, and
  the production build.

## Troubleshooting

Common issues:

1. **Connection refused to backend** — ensure FastAPI is running and
   `VITE_API_URL` matches.
2. **`llama-server binary not found`** — install llama.cpp or set
   `LLAMA_SERVER_BIN`.
3. **`llama-server did not become ready`** — check
   `api/logs/llama-<id>-<port>.log`; try a smaller context or larger timeout.
4. **Empty assistant replies** — reasoning models may fill the token budget
   with reasoning output; keep `MODEL_REASONING=off` or raise `max_tokens`.
5. **`409 Model already loaded`** — unload the current model first.
6. **Path rejected** — model paths must resolve inside `MODELS_DIR`.
7. **`npm install` peer dependency error** — use
   `npm install --legacy-peer-deps` (see Installation).
8. **Documents cannot be indexed / no embedding model configured** — put a GGUF
   embedding model in `api/models/` and set `EMBEDDING_MODEL_FILE` in
   `api/.env`, or set `EMBEDDING_BASE_URL`; check `GET /api/rag/embedding` for
   warnings and server state.
9. **RAG returns no excerpts** — tune `RAG_MIN_SCORE` using
   `POST /api/documents/search`, confirm documents are `INDEXED` and enabled,
   and re-index documents marked `stale` after changing embedding models.

## License

This project is licensed under the MIT License.
