import { useEffect, useState } from 'react'
import {
  Activity,
  Cpu,
  Database,
  HardDrive,
  Server,
} from 'lucide-react'

import { PageHeader } from '@/components/ui/PageHeader'
import { getSystemStatus } from '@/lib/api'
import type { SystemStatus } from '@/types'

function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null) return '—'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[unit]}`
}

function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  if (total < 60) return `${total}s`
  if (total < 3600) return `${Math.floor(total / 60)}m ${total % 60}s`
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  return `${hours}h ${minutes}m`
}

function runtimeLabel(status: SystemStatus | null): string {
  const runtime = status?.runtime
  if (!runtime) return 'UNREACHABLE'
  if (runtime.status === 'running') return 'RUNNING'
  if (runtime.managed) return runtime.status.toUpperCase()
  return runtime.reachable ? 'EXTERNAL' : 'OFFLINE'
}

export default function System() {
  const [status, setStatus] = useState<SystemStatus | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false

    const refresh = () => {
      getSystemStatus()
        .then((next) => {
          if (!cancelled) {
            setStatus(next)
            setError(null)
          }
        })
        .catch((cause: unknown) => {
          if (!cancelled) {
            setError(
              cause instanceof Error
                ? cause.message
                : 'Could not load system status.',
            )
          }
        })
    }

    refresh()
    const timer = window.setInterval(refresh, 5000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [])

  const runtime = status?.runtime
  const embedding = status?.embedding
  const vector = status?.vector_store
  const docs = status?.documents
  const models = status?.models
  const processInfo = status?.process
  const telemetry = status?.telemetry
  const concurrency = status?.concurrency
  const retrieval = status?.retrieval

  const running = runtime?.status === 'running'
  const diskPercent =
    models?.disk_total_bytes && models.disk_used_bytes != null
      ? Math.min(
          100,
          Math.max(
            0,
            (models.disk_used_bytes / models.disk_total_bytes) * 100,
          ),
        )
      : 0

  const services = [
    {
      key: 'inference',
      label: 'INFERENCE ENGINE',
      title: 'LLAMA.CPP',
      detail:
        runtime?.status === 'running'
          ? `${runtime.model_name ?? 'MODEL'} · RUNNING`
          : runtimeLabel(status),
      icon: Server,
    },
    {
      key: 'api',
      label: 'API',
      title: 'FASTAPI',
      detail: processInfo
        ? `PID ${processInfo.pid} · ${processInfo.cpu_count ?? '—'} CPU CORES`
        : 'CONNECTING',
      icon: Activity,
    },
    {
      key: 'vector',
      label: 'VECTOR DATABASE',
      title: (vector?.backend ?? 'unknown').toUpperCase(),
      detail: vector
        ? `${vector.ready ? 'READY' : 'UNAVAILABLE'}${
            vector.vectors != null ? ` · ${vector.vectors} VECTORS` : ''
          }`
        : 'LOADING',
      icon: Database,
    },
    {
      key: 'model',
      label: 'MODEL',
      title: runtime?.model_name ?? 'NONE',
      detail: running
        ? `${runtime?.model_quant ?? '—'} · ${
            runtime?.model_context?.toLocaleString() ?? '—'
          } CONTEXT`
        : 'NOT LOADED',
      icon: Cpu,
    },
    {
      key: 'embedding',
      label: 'EMBEDDING',
      title:
        embedding?.configured_model ?? embedding?.model ?? 'NOT CONFIGURED',
      detail: embedding
        ? `${embedding.status.toUpperCase()}${
            embedding.configured ? '' : ' · NOT CONFIGURED'
          }`
        : 'LOADING',
      icon: Server,
    },
    {
      key: 'storage',
      label: 'STORAGE',
      title: 'MODEL STORAGE',
      detail: models
        ? `${formatBytes(models.bytes)} · ${models.files} GGUF FILES${
            models.disk_free_bytes != null
              ? ` · ${formatBytes(models.disk_free_bytes)} FREE`
              : ''
          }`
        : 'LOADING',
      icon: HardDrive,
    },
  ]

  const metrics = [
    [
      'PROCESS RAM',
      processInfo?.memory_rss_bytes != null
        ? formatBytes(processInfo.memory_rss_bytes)
        : '—',
    ],
    [
      'API UPTIME',
      telemetry ? formatDuration(telemetry.uptime_seconds) : '—',
    ],
    ['REQUESTS', telemetry ? String(telemetry.requests_total) : '—'],
    [
      'AVG LATENCY',
      telemetry?.avg_latency_ms != null
        ? `${telemetry.avg_latency_ms.toFixed(0)} ms`
        : '—',
    ],
    [
      'GENERATION',
      concurrency ? (concurrency.generation_busy ? 'BUSY' : 'IDLE') : '—',
    ],
  ]

  return (
    <div>
      <PageHeader
        eyebrow="Local runtime status"
        title="SYSTEM"
        subtitle="Live state reported by this machine and its local backend."
      />

      <div className="px-7 py-8 lg:px-10">
        {error && !status && (
          <p
            role="alert"
            className="mb-6 border rule bg-[var(--surface)] px-5 py-4 text-xs text-[var(--warning)]"
          >
            {error}
          </p>
        )}

        {/* Runtime services */}
        <div className="grid border-t rule sm:grid-cols-2">
          {services.map((service) => (
            <div
              key={service.key}
              className="border-b rule p-7 sm:[&:nth-child(odd)]:border-r"
            >
              <div className="flex items-start justify-between">
                <div>
                  <div className="editorial-label">{service.label}</div>

                  <div className="mt-3 mono text-sm">{service.title}</div>

                  <div className="mt-1 mono text-[10px] text-[var(--muted)]">
                    ● {service.detail}
                  </div>
                </div>

                <service.icon
                  size={17}
                  strokeWidth={1.3}
                  className="text-[var(--muted)]"
                />
              </div>

              {service.key === 'storage' && (
                <div className="mt-5 progress" title="Disk usage">
                  <span style={{ width: `${diskPercent}%` }} />
                </div>
              )}
            </div>
          ))}
        </div>

        {(embedding && (!embedding.configured || embedding.error || embedding.warnings.length > 0)) ||
        (vector && !vector.ready) ? (
          <div className="mt-6 space-y-2">
            {embedding && !embedding.configured && (
              <p
                role="alert"
                className="border rule bg-[var(--surface)] px-4 py-3 text-xs text-[var(--warning)]"
              >
                No embedding model is configured. Document search and document
                indexing are unavailable until EMBEDDING_MODEL_FILE is set.
              </p>
            )}
            {embedding?.error && (
              <p
                role="alert"
                className="border rule bg-[var(--surface)] px-4 py-3 text-xs text-[var(--error)]"
              >
                Embedding server: {embedding.error}
              </p>
            )}
            {embedding?.warnings.map((warning) => (
              <p
                key={warning}
                role="note"
                className="border rule bg-[var(--surface)] px-4 py-3 text-xs text-[var(--warning)]"
              >
                {warning}
              </p>
            ))}
            {vector && !vector.ready && (
              <p
                role="alert"
                className="border rule bg-[var(--surface)] px-4 py-3 text-xs text-[var(--error)]"
              >
                Vector backend unavailable: {vector.reason ?? 'Unknown error'}
              </p>
            )}
          </div>
        ) : null}

        {/* Metrics */}
        <div className="mt-12">
          <div className="editorial-label mb-4">Process telemetry</div>

          <div className="grid grid-cols-2 gap-px border border-[var(--border)] bg-[var(--border)] sm:grid-cols-5">
            {metrics.map(([label, value]) => (
              <div key={label} className="bg-[var(--bg)] p-5">
                <div className="editorial-label">{label}</div>

                <div className="mt-3 mono text-lg">{value}</div>
              </div>
            ))}
          </div>

          {telemetry && (
            <p className="mt-3 mono text-[10px] text-[var(--muted)]">
              {telemetry.chat_requests} chat requests ·{' '}
              {telemetry.requests_in_flight} in flight ·{' '}
              {telemetry.client_errors} client errors ·{' '}
              {telemetry.server_errors} server errors · resets on restart
            </p>
          )}
        </div>

        {/* Architecture chains */}
        <div className="mt-10 grid gap-4 md:grid-cols-2">
          {/* Runtime chain */}
          <div className="border rule bg-[var(--surface)] p-6">
            <div className="editorial-label">Runtime chain</div>

            <div className="mt-5 mono text-xs leading-8">
              REACT (VITE)
              <br />
              ↓
              <br />
              FASTAPI
              <br />
              ↓
              <br />
              LLAMA.CPP
              <br />
              ↓
              <br />
              {runtime?.model_name ?? 'NO MODEL LOADED'}
            </div>

            {runtime?.active_base_url && (
              <div className="mt-4 mono text-[10px] text-[var(--muted)]">
                ACTIVE ENDPOINT · {runtime.active_base_url}
              </div>
            )}
          </div>

          {/* Retrieval chain */}
          <div className="border rule bg-[var(--surface)] p-6">
            <div className="editorial-label">Retrieval chain</div>

            <div className="mt-5 mono text-xs leading-8">
              DOCUMENTS ({docs?.total ?? '—'})
              <br />
              ↓
              <br />
              INDEXED ({docs?.indexed ?? '—'})
              <br />
              ↓
              <br />
              EMBEDDING ({embedding?.configured_model ?? 'NOT CONFIGURED'})
              <br />
              ↓
              <br />
              {(vector?.backend ?? 'UNKNOWN').toUpperCase()} (
              {vector?.ready ? 'READY' : 'UNAVAILABLE'})
            </div>

            {docs && (
              <div className="mt-4 mono text-[10px] text-[var(--muted)]">
                {docs.chunks} chunks · {docs.stale} stale ·{' '}
                {docs.processing} processing · {docs.errors} errors
              </div>
            )}
          </div>
        </div>

        {/* Retrieval configuration */}
        {retrieval && (
          <div className="mt-10 border rule bg-[var(--surface)] p-6">
            <div className="editorial-label">Retrieval settings</div>

            <div className="mt-4 grid grid-cols-2 gap-4 mono text-xs sm:grid-cols-5">
              <div>
                <div className="text-[10px] text-[var(--muted)]">TOP K</div>
                {retrieval.top_k}
              </div>
              <div>
                <div className="text-[10px] text-[var(--muted)]">
                  MIN SCORE
                </div>
                {retrieval.min_score}
              </div>
              <div>
                <div className="text-[10px] text-[var(--muted)]">
                  CHUNK SIZE
                </div>
                {retrieval.chunk_size}
              </div>
              <div>
                <div className="text-[10px] text-[var(--muted)]">OVERLAP</div>
                {retrieval.chunk_overlap}
              </div>
              <div>
                <div className="text-[10px] text-[var(--muted)]">
                  CONTEXT CHARS
                </div>
                {retrieval.max_context_chars}
              </div>
            </div>
          </div>
        )}

        {models && (
          <div className="mt-4 mono text-[10px] text-[var(--muted)]">
            Models directory · {models.models_dir} ·{' '}
            {models.registered} registered
          </div>
        )}
      </div>
    </div>
  )
}
