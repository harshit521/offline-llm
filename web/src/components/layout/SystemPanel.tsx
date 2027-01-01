import { useEffect, useState } from 'react'
import { WifiOff } from 'lucide-react'
import type { ReactNode } from 'react'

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
  return `${Math.floor(total / 3600)}h ${Math.floor((total % 3600) / 60)}m`
}

function Item({
  label,
  children,
}: {
  label: string
  children: ReactNode
}) {
  return (
    <div className="border-t rule py-4">
      <div className="editorial-label mb-2">{label}</div>
      {children}
    </div>
  )
}

export function SystemPanel() {
  const [status, setStatus] = useState<SystemStatus | null>(null)

  useEffect(() => {
    let cancelled = false

    const refresh = () => {
      getSystemStatus()
        .then((next) => {
          if (!cancelled) setStatus(next)
        })
        .catch(() => undefined)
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
  const telemetry = status?.telemetry
  const processInfo = status?.process
  const vector = status?.vector_store
  const docs = status?.documents
  const running = runtime?.status === 'running'

  return (
    <aside className="sticky top-0 h-screen border-l rule bg-[var(--surface)] px-5 py-6 max-lg:hidden">
      <div className="mb-6 flex items-center justify-between">
        <span className="editorial-label">Local Environment</span>
        <span className="mono text-[10px] text-[var(--muted)]">01</span>
      </div>

      <Item label="Model">
        <div className="mono text-sm">
          {runtime?.model_name ?? 'NO MODEL LOADED'}
        </div>
        <div className="mono mt-1 text-[11px] text-[var(--muted)]">
          {running
            ? `${runtime.model_quant ?? '—'} · ${
                runtime.model_context?.toLocaleString() ?? '—'
              } CONTEXT`
            : 'LOAD A MODEL IN MODELS'}
        </div>
      </Item>

      <Item label="Runtime">
        <div className="mono flex items-center gap-2 text-xs">
          LLAMA.CPP
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              running ? 'bg-[var(--success)]' : 'bg-[var(--muted)]'
            }`}
          />
          {runtime?.status.toUpperCase() ?? 'UNKNOWN'}
        </div>
        {runtime?.base_url && (
          <div className="mono mt-1 text-[10px] text-[var(--muted)]">
            PORT {runtime.port ?? '—'} · PID {runtime.pid ?? '—'}
          </div>
        )}
        {runtime?.reachable && !running && (
          <div className="mono mt-1 text-[10px] text-[var(--muted)]">
            EXTERNAL · {runtime.active_base_url}
          </div>
        )}
      </Item>

      <Item label="Embedding">
        <div className="mono flex items-center gap-2 text-xs">
          {embedding?.configured_model ?? 'NOT CONFIGURED'}
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              embedding?.configured
                ? 'bg-[var(--success)]'
                : 'bg-[var(--warning)]'
            }`}
          />
          {embedding?.status.toUpperCase() ?? 'UNKNOWN'}
        </div>
        {embedding && embedding.warnings.length > 0 && (
          <div className="mt-1 text-[10px] leading-4 text-[var(--warning)]">
            {embedding.warnings[0]}
          </div>
        )}
      </Item>

      <Item label="Knowledge Base">
        <div className="mono space-y-2 text-xs">
          <div className="flex justify-between">
            <span>DOCUMENTS</span>
            <span>{docs?.indexed ?? '—'}</span>
          </div>
          <div className="flex justify-between">
            <span>CHUNKS</span>
            <span>{docs?.chunks ?? '—'}</span>
          </div>
          <div className="flex justify-between">
            <span>STALE</span>
            <span>{docs?.stale ?? '—'}</span>
          </div>
          <div className="flex justify-between">
            <span>VECTORS</span>
            <span>{vector?.vectors ?? '—'}</span>
          </div>
        </div>
      </Item>

      <Item label="Telemetry">
        <div className="grid grid-cols-2 gap-3 mono text-xs">
          <div>
            <div>
              {telemetry?.avg_latency_ms != null
                ? `${telemetry.avg_latency_ms.toFixed(0)} ms`
                : '—'}
            </div>
            <div className="mt-1 text-[10px] text-[var(--muted)]">
              AVG LATENCY
            </div>
          </div>

          <div>
            <div>{telemetry?.requests_total ?? '—'}</div>
            <div className="mt-1 text-[10px] text-[var(--muted)]">
              REQUESTS
            </div>
          </div>
        </div>
        <div className="mono mt-2 text-[10px] text-[var(--muted)]">
          {telemetry ? `UP ${formatDuration(telemetry.uptime_seconds)}` : ''}
          {telemetry && telemetry.chat_requests > 0
            ? ` · ${telemetry.chat_requests} CHAT`
            : ''}
        </div>
      </Item>

      <Item label="Process">
        <div className="mono space-y-2 text-xs">
          <div className="flex justify-between">
            <span>RAM</span>
            <span>{formatBytes(processInfo?.memory_rss_bytes)}</span>
          </div>

          <div className="flex justify-between">
            <span>CPU CORES</span>
            <span>{processInfo?.cpu_count ?? '—'}</span>
          </div>

          <div className="flex justify-between">
            <span>PID</span>
            <span>{processInfo?.pid ?? '—'}</span>
          </div>
        </div>
      </Item>

      <Item label="Network">
        <div className="flex items-center gap-2 mono text-xs">
          <WifiOff size={14} />
          OFFLINE
        </div>

        <div className="mt-1 mono text-[10px] text-[var(--muted)]">
          LOCAL BACKEND ONLY
        </div>
      </Item>

      <div className="mt-5 border-t rule pt-4 text-[10px] leading-5 text-[var(--muted)]">
        All AI processing happens on this device.
      </div>
    </aside>
  )
}
