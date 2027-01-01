import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

import config
import desktop_settings
import rag_config
import telemetry
from documents import prepare as prepare_documents
from downloads import download_manager
from embedding_server import embedding_server
from models import init_db
from routes.chat import router as chat_router
from routes.desktop import router as desktop_router
from routes.models import router as models_router
from routes.rag import router as rag_router
from routes.system import router as system_router
from runtime import runtime_manager
from setup_manager import setup_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("offline_llm.app")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    config.ensure_directories()
    rag_config.ensure_storage_directories()
    prepare_documents()
    logger.info("Models directory: %s", config.MODELS_DIR)
    if config.DESKTOP_MODE:
        desktop_settings.apply_persisted_settings()
        logger.info("Desktop data directory: %s", config.DATA_DIR)
        # A completed setup restores its services on the next launch without
        # making the HTTP server wait for model loading.
        setup_manager.schedule_bootstrap()
    try:
        yield
    finally:
        await setup_manager.shutdown()
        await download_manager.shutdown()
        await embedding_server.shutdown()
        await runtime_manager.shutdown()


app = FastAPI(title="Offline LLM API", lifespan=lifespan)


@app.middleware("http")
async def record_request_telemetry(request: Request, call_next):
    started = time.perf_counter()
    telemetry.request_started()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        telemetry.record_request(
            request.method,
            request.url.path,
            status,
            time.perf_counter() - started,
        )


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        # Tauri webview origins (macOS/Linux custom scheme, Windows localhost)
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(chat_router)
app.include_router(models_router)
app.include_router(system_router)
app.include_router(rag_router)
app.include_router(desktop_router)


@app.get("/")
async def root():
    return {"message": "Offline LLM API is running"}


@app.get("/health")
async def health():
    return {"status": "ok"}
