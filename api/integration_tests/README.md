# Integration scripts

These scripts exercise the backend against a real, externally running
`llama-server` (and a model loaded on it). They are **not** part of the unit
test suite in `api/tests` and are never run by CI.

- Each script points `DATABASE_URL`, `MODELS_DIR`, `DOCUMENT_DIR`, and
  `VECTOR_DB_DIR` at a temporary directory, so `api/database.sqlite` is never
  touched.
- Each script checks the `llama-server` `/health` endpoint first and exits
  cleanly with a `SKIP:` message when no server is reachable.

Run from the repository root:

```bash
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_context_manager.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_context_integration.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_long_memory.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_memory_service.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_memory_integration.py
LLAMA_BASE_URL=http://127.0.0.1:8080 python3 api/integration_tests/test_concurrency.py
```
