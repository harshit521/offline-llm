export interface Conversation {
  id: string
  title: string
  preview: string
  time: string
  messages: number
  model: string
}

export interface ChatMessage {
  role: 'USER' | 'ASSISTANT'
  text: string
  time: string
  /** Document excerpts that backed this answer (retrieval-augmented replies). */
  sources?: DocumentSource[]
}

/** One retrieved excerpt cited by an answer, as returned by the backend. */
export interface DocumentSource {
  n: number
  document_id: string
  document_name: string
  page: number | null
  chunk_index: number
  score: number
  snippet: string
}

export type DocumentStatus = 'PROCESSING' | 'INDEXED' | 'ERROR'

/** A document in the local knowledge base (GET /api/documents). */
export interface DocumentRecord {
  id: string
  name: string
  type: string
  size: number
  status: DocumentStatus
  error: string | null
  pages: number | null
  chunks: number
  embedding: string | null
  /** Indexed with a different embedding model than the configured one. */
  stale: boolean
  /** Whether the document is used as chat context. */
  enabled: boolean
  /** Live indexing stage while PROCESSING; null otherwise. */
  progress?: DocumentProgress | null
  created_at: string | null
  updated_at: string | null
}

/** Live stage reported while a document is being indexed. */
export interface DocumentProgress {
  stage: string
  current: number | null
  total: number | null
}

export interface DocumentChunkPreview {
  index: number
  page: number | null
  text: string
}

export interface DocumentDetail extends DocumentRecord {
  chunk_preview: DocumentChunkPreview[]
}

/** GET /api/rag/embedding */
export interface EmbeddingStatus {
  status: RuntimeStatusValue
  configured: boolean
  configured_model: string | null
  /** True when an externally supervised embedding server is used. */
  external: boolean
  model: string | null
  port: number | null
  pid: number | null
  base_url: string | null
  error: string | null
  settings: {
    context: number
    pooling: string
    batch_size: number
    gpu_layers: number | null
    threads: number | null
  }
  /** Configuration problems, e.g. chunks larger than the embedding window. */
  warnings: string[]
}

export interface ChatApiResponse {
  content: string
  model?: string
  usage?: {
    prompt_tokens?: number
    completion_tokens?: number
    total_tokens?: number
  }
  conversation_id?: string
  conversation_title?: string
  sources?: DocumentSource[]
}

/** A message as stored by the backend. */
export interface PersistedMessage {
  id: string
  conversation_id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  tokens: number
  /** Retrieval sources persisted with this assistant message, if any. */
  sources?: DocumentSource[]
  created_at: string | null
}

/** Conversation row returned by the list endpoint. */
export interface ConversationSummary {
  id: string
  title: string
  model: string | null
  created_at: string | null
  updated_at: string | null
  message_count: number
  preview: string
}

/** Conversation row including its ordered messages. */
export interface ConversationDetail extends ConversationSummary {
  messages: PersistedMessage[]
}

/** One maintenance capability reported by the backend. */
export interface Capability {
  supported: boolean
  endpoint: string | null
  reason: string | null
}

/** Maintenance capabilities exposed by GET /api/system/capabilities. */
export interface SystemCapabilities {
  clear_history: Capability
  clear_documents: Capability
  clear_cache: Capability
}

export interface VectorStoreStatus {
  backend: string
  ready: boolean
  location: string | null
  reason: string | null
  vectors: number | null
}

export interface DocumentStats {
  total: number
  indexed: number
  processing: number
  errors: number
  stale: number
  enabled: number
  chunks: number
  bytes: number
  embedding_model: string | null
}

export interface ModelStoreStatus {
  registered: number
  files: number
  bytes: number
  registered_bytes: number
  models_dir: string
  disk_total_bytes: number | null
  disk_free_bytes: number | null
  disk_used_bytes: number | null
}

export interface ProcessStatus {
  pid: number
  python: string
  platform: string
  cpu_count: number | null
  memory_rss_bytes: number | null
}

export interface RequestTelemetry {
  uptime_seconds: number
  requests_total: number
  requests_in_flight: number
  chat_requests: number
  client_errors: number
  server_errors: number
  avg_latency_ms: number | null
  last_latency_ms: number | null
}

export interface RetrievalSettings {
  top_k: number
  min_score: number
  chunk_size: number
  chunk_overlap: number
  max_context_chars: number
}

/** Real backend state exposed by GET /api/system/status. */
export interface SystemStatus {
  status: string
  service: string
  timestamp: string
  runtime: RuntimeStatus
  embedding: EmbeddingStatus
  vector_store: VectorStoreStatus
  documents: DocumentStats
  models: ModelStoreStatus
  process: ProcessStatus
  concurrency: {
    generation_busy: boolean
    mode: string
  }
  telemetry: RequestTelemetry
  retrieval: RetrievalSettings
}

/** A GGUF file recorded in the backend model registry. */
export interface RegisteredModel {
  id: string
  name: string
  path: string
  quant: string
  size: number
  context: number
  created_at: string | null
  loaded: boolean
  status: 'loaded' | 'available'
}

export type RuntimeStatusValue =
  | 'unloaded'
  | 'starting'
  | 'running'
  | 'stopping'
  | 'error'

export interface RuntimeStatus {
  status: RuntimeStatusValue
  model_id: string | null
  model_name: string | null
  model_quant: string | null
  model_context: number | null
  port: number | null
  pid: number | null
  base_url: string | null
  started_at: string | null
  error: string | null
  managed: boolean
  external_url: string
  reachable: boolean
  active_base_url: string
  models_dir: string
}

export type DownloadStatus =
  | 'queued'
  | 'downloading'
  | 'completed'
  | 'failed'
  | 'cancelled'

export interface DownloadProgress {
  id: string
  repo_id: string
  filename: string
  context: number
  status: DownloadStatus
  downloaded: number
  total: number | null
  percent: number | null
  error: string | null
  model_id: string | null
  path: string | null
  created_at: string
  updated_at: string
}
