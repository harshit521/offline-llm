import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Circle,
  Cpu,
  Database,
  HardDrive,
  LoaderCircle,
  RefreshCw,
  ScrollText,
  Server,
  ShieldCheck,
  X,
} from 'lucide-react'

import type {
  SetupHealthCheck,
  SetupModel,
  SetupSnapshot,
  SetupState,
  SetupStep,
} from '@/types'
import { DiagnosticsDialog } from './DiagnosticsDialog'
import { formatBytes, formatEta, formatSpeed, percentLabel } from './format'

const STATE_LABEL: Record<SetupState, string> = {
  NOT_STARTED: 'Ready to begin',
  CHECKING_SYSTEM: 'Checking system compatibility',
  CHECKING_DISK_SPACE: 'Checking available storage',
  INSTALLING_RUNTIME: 'Installing llama.cpp runtime',
  DOWNLOADING_CHAT_MODEL: 'Downloading chat model',
  DOWNLOADING_EMBEDDING_MODEL: 'Downloading embedding model',
  INITIALIZING_DATABASE: 'Initializing database',
  CONFIGURING_BACKEND: 'Configuring backend',
  STARTING_SERVICES: 'Starting local services',
  VERIFYING_HEALTH: 'Verifying local services',
  COMPLETED: 'Everything is ready',
  FAILED: 'Setup needs attention',
}

function StepStatusIcon({ status }: { status: SetupStep['status'] }) {
  if (status === 'completed' || status === 'skipped') {
    return (
      <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--success)]/15 text-[var(--success)]">
        <Check size={12} strokeWidth={2.5} />
      </span>
    )
  }
  if (status === 'active') {
    return (
      <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full border border-[var(--accent)] text-[var(--accent)]">
        <LoaderCircle size={12} className="animate-spin" />
      </span>
    )
  }
  if (status === 'failed') {
    return (
      <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--error)]/15 text-[var(--error)]">
        <X size={12} strokeWidth={2.5} />
      </span>
    )
  }
  return (
    <span className="grid h-5 w-5 shrink-0 place-items-center text-[var(--muted)]">
      <Circle size={10} />
    </span>
  )
}

function ProgressBar({
  percent,
  label,
  valueText,
}: {
  percent: number | null | undefined
  label: string
  valueText?: string
}) {
  const clamped =
    percent == null || !Number.isFinite(percent)
      ? 0
      : Math.max(0, Math.min(100, percent))
  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between gap-3 text-[10px] text-[var(--muted)]">
        <span className="editorial-label">{label}</span>
        <span className="mono">
          {valueText ?? (percent == null ? '—' : percentLabel(percent))}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(clamped)}
        className="h-1.5 w-full overflow-hidden bg-[var(--surface-2)]"
      >
        <div
          className="h-full bg-[var(--accent)] transition-[width] duration-300"
          style={{ width: `${clamped}%` }}
        />
      </div>
    </div>
  )
}

function InfoRow({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b rule py-2.5 last:border-b-0">
      <span className="text-xs text-[var(--muted)]">{label}</span>
      <span className="text-right text-xs">{children}</span>
    </div>
  )
}

function Card({
  title,
  icon,
  children,
}: {
  title: string
  icon?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section className="border rule bg-[var(--surface)] p-4">
      <div className="mb-2 flex items-center gap-2">
        {icon}
        <h3 className="editorial-label !text-[var(--text)]">{title}</h3>
      </div>
      {children}
    </section>
  )
}

function ModelProgress({
  model,
  fallbackName,
}: {
  model: SetupModel | null
  fallbackName: string
}) {
  const progress = model?.progress
  const percent = progress?.percent ?? (model?.status === 'completed' ? 100 : 0)
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs font-medium">
          {model?.display_name ?? fallbackName}
        </span>
        <span className="mono text-[10px] text-[var(--muted)]">
          {model?.status ?? 'pending'}
        </span>
      </div>
      <ProgressBar
        percent={percent}
        label={`${model?.display_name ?? fallbackName} download progress`}
      />
      {progress && (
        <div className="mono flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-[var(--muted)]">
          <span>
            {formatBytes(progress.downloaded)} / {formatBytes(progress.total)}
          </span>
          <span>{formatSpeed(progress.bytes_per_second)}</span>
          <span>ETA {formatEta(progress.eta_seconds)}</span>
        </div>
      )}
      {model && (
        <p className="text-[10px] text-[var(--muted)]">
          {model.repo_id} · {model.quant} · SHA-256 verified
        </p>
      )}
    </div>
  )
}

function HealthList({ checks }: { checks: SetupHealthCheck[] }) {
  return (
    <ul className="space-y-2">
      {checks.map((check) => (
        <li key={check.name} className="flex items-start gap-2.5">
          <span
            className={`mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-full ${
              check.ok
                ? 'bg-[var(--success)]/15 text-[var(--success)]'
                : 'bg-[var(--error)]/15 text-[var(--error)]'
            }`}
          >
            {check.ok ? (
              <Check size={10} strokeWidth={3} />
            ) : (
              <X size={10} strokeWidth={3} />
            )}
          </span>
          <span className="min-w-0">
            <span className="block text-xs">{check.name}</span>
            <span className="mono block text-[10px] text-[var(--muted)]">
              {check.detail}
            </span>
          </span>
        </li>
      ))}
    </ul>
  )
}

function ActiveStateDetail({ snapshot }: { snapshot: SetupSnapshot }) {
  const { state, system, disk, runtime, models, database, services, health } =
    snapshot

  switch (state) {
    case 'CHECKING_SYSTEM':
      return (
        <div className="space-y-4">
          <p className="text-sm leading-6 text-[var(--muted)]">
            Inspecting your operating system, processor, memory, and graphics
            acceleration. No data leaves this device.
          </p>
          {system ? (
            <div>
              <InfoRow label="Operating system">
                {system.os_name} {system.os_version}
              </InfoRow>
              <InfoRow label="Architecture">
                <span className="mono">{system.arch}</span>
              </InfoRow>
              <InfoRow label="Processor">{system.cpu_model}</InfoRow>
              <InfoRow label="Logical cores">{system.cpu_count ?? '—'}</InfoRow>
              <InfoRow label="Memory">
                {formatBytes(system.memory_total_bytes)}
              </InfoRow>
            </div>
          ) : (
            <p className="text-xs text-[var(--muted)]">
              Waiting for system information…
            </p>
          )}
          {runtime && (
            <p className="text-xs text-[var(--muted)]">
              Selected runtime: llama.cpp {runtime.release}{' '}
              {runtime.label ? `(${runtime.label})` : ''}
            </p>
          )}
        </div>
      )

    case 'CHECKING_DISK_SPACE':
      return (
        <div className="space-y-4">
          <p className="text-sm leading-6 text-[var(--muted)]">
            Checking that the application data directory has room for the
            runtime, models, and local database.
          </p>
          {disk && (
            <div>
              <InfoRow label="Data directory">
                <span className="mono break-all">{disk.path}</span>
              </InfoRow>
              <InfoRow label="Free space">
                {formatBytes(disk.free_bytes)}
              </InfoRow>
              <InfoRow label="Required">
                {formatBytes(disk.required_bytes)}
              </InfoRow>
              <InfoRow label="Models">
                {formatBytes(disk.models_bytes)}
              </InfoRow>
              <InfoRow label="Runtime (download + extract)">
                {formatBytes(disk.runtime_bytes)}
              </InfoRow>
            </div>
          )}
          {snapshot.estimated && !disk && (
            <p className="text-xs text-[var(--muted)]">
              Estimated space required:{' '}
              {formatBytes(snapshot.estimated.required_disk_bytes)}
            </p>
          )}
        </div>
      )

    case 'INSTALLING_RUNTIME':
      return (
        <div className="space-y-4">
          {runtime ? (
            <>
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="text-sm font-medium">
                  llama.cpp {runtime.release}{' '}
                  {runtime.label ? `· ${runtime.label}` : ''}
                </span>
                <span className="mono text-[10px] text-[var(--muted)]">
                  {runtime.status ?? 'pending'}
                </span>
              </div>
              <ProgressBar
                percent={
                  runtime.percent ?? (runtime.status === 'ready' ? 100 : 0)
                }
                label="llama.cpp runtime installation progress"
              />
              <div className="mono flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-[var(--muted)]">
                <span>
                  {formatBytes(runtime.downloaded)} /{' '}
                  {formatBytes(runtime.total)}
                </span>
                {runtime.message && <span>{runtime.message}</span>}
              </div>
              <p className="text-xs leading-5 text-[var(--muted)]">
                Downloaded from the official ggml-org/llama.cpp release,
                checksum-verified, extracted safely, and checked with
                llama-server --version before use.
              </p>
            </>
          ) : (
            <p className="text-xs text-[var(--muted)]">
              Preparing runtime download…
            </p>
          )}
        </div>
      )

    case 'DOWNLOADING_CHAT_MODEL':
      return (
        <div className="space-y-5">
          <ModelProgress
            model={models.chat}
            fallbackName={snapshot.descriptors.chat.display_name}
          />
          <p className="text-xs leading-5 text-[var(--muted)]">
            Downloads resume from the saved partial file if interrupted. Each
            file is pinned to an exact revision and verified with SHA-256 and a
            GGUF header check.
          </p>
        </div>
      )

    case 'DOWNLOADING_EMBEDDING_MODEL':
      return (
        <div className="space-y-5">
          <ModelProgress
            model={models.embedding}
            fallbackName={snapshot.descriptors.embedding.display_name}
          />
          <p className="text-xs leading-5 text-[var(--muted)]">
            The embedding model powers local document search and RAG. It is
            downloaded once and reused across app updates.
          </p>
        </div>
      )

    case 'INITIALIZING_DATABASE':
      return (
        <div className="space-y-4">
          <p className="text-sm leading-6 text-[var(--muted)]">
            Initializing the local SQLite database, applying schema migrations,
            and running an integrity check.
          </p>
          {database && (
            <div>
              <InfoRow label="Database file">
                <span className="mono break-all">{database.path}</span>
              </InfoRow>
              <InfoRow label="Schema version">
                v{database.schema_version}
              </InfoRow>
              <InfoRow label="Integrity check">{database.integrity}</InfoRow>
              <InfoRow label="Foreign keys">
                {database.foreign_keys ? 'enabled' : 'disabled'}
              </InfoRow>
              <InfoRow label="Tables">{database.tables.length}</InfoRow>
            </div>
          )}
        </div>
      )

    case 'CONFIGURING_BACKEND':
      return (
        <div className="space-y-4">
          <p className="text-sm leading-6 text-[var(--muted)]">
            Saving the verified runtime and model locations, then registering
            the chat model with the local backend.
          </p>
          {snapshot.configuration && (
            <div>
              <InfoRow label="Configuration file">
                <span className="mono break-all">
                  {String(snapshot.configuration.path ?? '')}
                </span>
              </InfoRow>
              <InfoRow label="Backend port">
                {String(snapshot.configuration.backend_port ?? '—')}
              </InfoRow>
              <InfoRow label="Chat model">
                <span className="mono break-all">
                  {String(snapshot.configuration.chat_model_path ?? '')}
                </span>
              </InfoRow>
              <InfoRow label="Embedding model">
                <span className="mono break-all">
                  {String(snapshot.configuration.embedding_model_path ?? '')}
                </span>
              </InfoRow>
            </div>
          )}
        </div>
      )

    case 'STARTING_SERVICES':
      return (
        <div className="space-y-4">
          <p className="text-sm leading-6 text-[var(--muted)]">
            Starting separate local llama-server processes for chat and
            embeddings, each bound to loopback.
          </p>
          <div className="space-y-3">
            {(['chat', 'embedding'] as const).map((role) => {
              const service = services?.[role]
              return (
                <div
                  key={role}
                  className="flex items-center justify-between gap-4 border rule bg-[var(--bg)] px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-medium capitalize">
                      {role === 'chat'
                        ? 'Chat inference'
                        : 'Embedding inference'}
                    </div>
                    <div className="mono mt-0.5 truncate text-[10px] text-[var(--muted)]">
                      {service?.base_url ??
                        'Waiting for a loopback port and health confirmation…'}
                    </div>
                  </div>
                  <span
                    className={`mono shrink-0 text-[10px] uppercase ${
                      service?.status === 'running'
                        ? 'text-[var(--success)]'
                        : service?.status === 'error'
                          ? 'text-[var(--error)]'
                          : 'text-[var(--muted)]'
                    }`}
                  >
                    {service?.status ?? 'pending'}
                  </span>
                </div>
              )
            })}
          </div>
        </div>
      )

    case 'VERIFYING_HEALTH':
      return (
        <div className="space-y-4">
          <p className="text-sm leading-6 text-[var(--muted)]">
            Checking the local backend, chat server, embedding server, and
            database before setup is marked complete.
          </p>
          {health ? (
            <HealthList checks={health.checks} />
          ) : (
            <p className="text-xs text-[var(--muted)]">
              Running health checks…
            </p>
          )}
        </div>
      )

    case 'FAILED':
      return snapshot.error ? (
        <div
          role="alert"
          className="border border-[var(--error)]/50 bg-[var(--error)]/10 p-4"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle
              size={16}
              className="mt-0.5 shrink-0 text-[var(--error)]"
            />
            <div className="min-w-0">
              <div className="text-sm font-semibold text-[var(--text)]">
                {snapshot.error.message}
              </div>
              {snapshot.error.hint && (
                <p className="mt-2 text-xs leading-5 text-[var(--muted)]">
                  {snapshot.error.hint}
                </p>
              )}
              <p className="mono mt-2 text-[10px] text-[var(--muted)]">
                Code: {snapshot.error.code}
                {snapshot.error.step
                  ? ` · Step: ${snapshot.error.step}`
                  : ''}
              </p>
            </div>
          </div>
        </div>
      ) : (
        <p className="text-sm text-[var(--muted)]">Setup did not complete.</p>
      )

    default:
      return null
  }
}

function AvailableDetails({ snapshot }: { snapshot: SetupSnapshot }) {
  const hasDetails =
    snapshot.system ||
    snapshot.runtime ||
    snapshot.models.chat ||
    snapshot.models.embedding ||
    snapshot.database ||
    snapshot.services ||
    snapshot.health
  if (!hasDetails) return null

  return (
    <div className="mt-8 grid gap-4 md:grid-cols-2">
      {snapshot.system && (
        <Card title="Detected system" icon={<Cpu size={13} />}>
          <InfoRow label="Platform">
            {snapshot.system.os_name} · {snapshot.system.arch}
          </InfoRow>
          <InfoRow label="Processor">{snapshot.system.cpu_model}</InfoRow>
          <InfoRow label="Memory">
            {formatBytes(snapshot.system.memory_total_bytes)}
          </InfoRow>
          <InfoRow label="Acceleration">
            {[
              snapshot.system.acceleration.metal && 'Metal',
              snapshot.system.acceleration.vulkan && 'Vulkan',
              snapshot.system.acceleration.cuda && 'CUDA',
              !snapshot.system.acceleration.metal &&
                !snapshot.system.acceleration.vulkan &&
                !snapshot.system.acceleration.cuda &&
                'CPU',
            ]
              .filter(Boolean)
              .join(' · ')}
          </InfoRow>
        </Card>
      )}

      {snapshot.disk && (
        <Card title="Storage" icon={<HardDrive size={13} />}>
          <InfoRow label="Data directory">
            <span className="mono break-all">{snapshot.disk.path}</span>
          </InfoRow>
          <InfoRow label="Free">
            {formatBytes(snapshot.disk.free_bytes)}
          </InfoRow>
          <InfoRow label="Required">
            {formatBytes(snapshot.disk.required_bytes)}
          </InfoRow>
        </Card>
      )}

      {snapshot.runtime && (
        <Card title="llama.cpp runtime" icon={<Server size={13} />}>
          <InfoRow label="Release">
            <span className="mono">{snapshot.runtime.release}</span>
          </InfoRow>
          <InfoRow label="Variant">
            {snapshot.runtime.label ?? snapshot.runtime.variant ?? '—'}
          </InfoRow>
          <InfoRow label="Status">
            {snapshot.runtime.status ?? 'pending'}
          </InfoRow>
          {snapshot.runtime.server_path && (
            <InfoRow label="Executable">
              <span className="mono break-all">
                {snapshot.runtime.server_path}
              </span>
            </InfoRow>
          )}
        </Card>
      )}

      {(snapshot.models.chat || snapshot.models.embedding) && (
        <Card title="Models" icon={<ShieldCheck size={13} />}>
          <div className="space-y-4 pt-1">
            {snapshot.models.chat && (
              <ModelProgress
                model={snapshot.models.chat}
                fallbackName={snapshot.descriptors.chat.display_name}
              />
            )}
            {snapshot.models.embedding && (
              <ModelProgress
                model={snapshot.models.embedding}
                fallbackName={snapshot.descriptors.embedding.display_name}
              />
            )}
          </div>
        </Card>
      )}

      {snapshot.database && (
        <Card title="Database" icon={<Database size={13} />}>
          <InfoRow label="File">
            <span className="mono break-all">{snapshot.database.path}</span>
          </InfoRow>
          <InfoRow label="Schema">v{snapshot.database.schema_version}</InfoRow>
          <InfoRow label="Integrity">{snapshot.database.integrity}</InfoRow>
        </Card>
      )}

      {snapshot.services && (
        <Card title="Local services" icon={<Server size={13} />}>
          {(['backend', 'chat', 'embedding'] as const).map((role) => {
            const service = snapshot.services?.[role]
            return (
              <InfoRow key={role} label={`${role} service`}>
                <span className="mono">
                  {service?.status ?? 'pending'}
                  {service?.port ? ` :${service.port}` : ''}
                  {service?.pid ? ` · pid ${service.pid}` : ''}
                </span>
              </InfoRow>
            )
          })}
        </Card>
      )}

      {snapshot.health && (
        <Card title="Last health verification">
          <HealthList checks={snapshot.health.checks} />
        </Card>
      )}
    </div>
  )
}

export function SetupWizard({
  snapshot,
  onStart,
  onCancel,
  onEnter,
  onRetryConnection,
}: {
  snapshot: SetupSnapshot
  onStart: () => Promise<void>
  onCancel: () => Promise<void>
  onEnter: () => void
  onRetryConnection?: () => void
}) {
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false)
  const [busy, setBusy] = useState<'start' | 'cancel' | null>(null)
  const [actionError, setActionError] = useState('')

  useEffect(() => {
    const saved = localStorage.getItem('offline-theme') as
      | 'light'
      | 'dark'
      | null
    const theme =
      saved ??
      (window.matchMedia?.('(prefers-color-scheme: dark)').matches
        ? 'dark'
        : 'light')
    document.documentElement.classList.toggle('dark', theme === 'dark')
  }, [])

  const run = async (kind: 'start' | 'cancel', action: () => Promise<void>) => {
    setBusy(kind)
    setActionError('')
    try {
      await action()
    } catch (error) {
      setActionError(
        error instanceof Error ? error.message : 'Could not update setup state.',
      )
    } finally {
      setBusy(null)
    }
  }

  const steps = useMemo(
    () => Object.entries(snapshot.steps ?? {}),
    [snapshot.steps],
  )
  const isWelcome =
    snapshot.state === 'NOT_STARTED' &&
    snapshot.attempt === 0 &&
    !snapshot.running
  const isComplete = snapshot.state === 'COMPLETED'
  const isFailed = snapshot.state === 'FAILED'
  const isCancelled = isFailed && snapshot.error?.code === 'cancelled'

  if (isWelcome) {
    return (
      <main className="min-h-screen bg-[var(--bg)] px-6 py-12 text-[var(--text)]">
        <div className="mx-auto flex min-h-[80vh] w-full max-w-3xl flex-col justify-center">
          <div className="editorial-label">Offline LLM · First-run setup</div>
          <h1 className="page-title mt-4 max-w-2xl">
            Your AI. Your Machine. Your Privacy.
          </h1>
          <p className="mt-5 max-w-xl text-base leading-7 text-[var(--muted)]">
            Set up your private AI workspace. Everything runs locally on your
            computer.
          </p>

          <div className="mt-10 grid gap-px border rule bg-[var(--border)] sm:grid-cols-3">
            <div className="bg-[var(--surface)] p-4">
              <div className="editorial-label">Runtime</div>
              <div className="mt-1.5 text-sm">
                llama.cpp{' '}
                <span className="mono text-xs">
                  {snapshot.runtime?.release ?? 'pinned release'}
                </span>
              </div>
              <div className="mt-1 text-[10px] text-[var(--muted)]">
                Auto-selected for this machine
              </div>
            </div>
            <div className="bg-[var(--surface)] p-4">
              <div className="editorial-label">Chat model</div>
              <div className="mt-1.5 truncate text-sm">
                {snapshot.descriptors.chat.display_name}
              </div>
              <div className="mono mt-1 text-[10px] text-[var(--muted)]">
                {formatBytes(snapshot.descriptors.chat.size)}
              </div>
            </div>
            <div className="bg-[var(--surface)] p-4">
              <div className="editorial-label">Embedding model</div>
              <div className="mt-1.5 truncate text-sm">
                {snapshot.descriptors.embedding.display_name}
              </div>
              <div className="mono mt-1 text-[10px] text-[var(--muted)]">
                {formatBytes(snapshot.descriptors.embedding.size)}
              </div>
            </div>
          </div>

          <div className="mt-6 grid gap-2 text-xs leading-6 text-[var(--muted)] sm:grid-cols-2">
            <p>
              <span className="text-[var(--text)]">One-time downloads.</span>{' '}
              Setup needs internet access to fetch the pinned runtime and
              models. After setup, inference and document search run entirely
              offline.
            </p>
            <p>
              <span className="text-[var(--text)]">Your data stays yours.</span>{' '}
              Models, conversations, documents, and logs are stored in{' '}
              <span className="mono break-all text-[var(--text)]">
                {snapshot.paths.data_dir}
              </span>
              , outside the app installation.
            </p>
          </div>

          <div className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-[10px] text-[var(--muted)]">
            <span className="mono">
              Estimated download + extraction:{' '}
              {formatBytes(snapshot.estimated?.required_disk_bytes)}
            </span>
            <span className="mono">
              {snapshot.descriptors.chat.repo_id} ·{' '}
              {snapshot.descriptors.chat.quant}
            </span>
          </div>

          {actionError && (
            <p role="alert" className="mt-4 text-sm text-[var(--error)]">
              {actionError}
            </p>
          )}

          <div className="mt-8 flex flex-wrap items-center gap-4">
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void run('start', onStart)}
              className="inline-flex items-center gap-2 bg-[var(--accent)] px-5 py-3 text-sm font-medium text-[var(--bg)] transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {busy === 'start' ? (
                <LoaderCircle size={15} className="animate-spin" />
              ) : (
                <ShieldCheck size={15} />
              )}
              Set up my workspace
              <ArrowRight size={14} />
            </button>
            <button
              type="button"
              onClick={() => setDiagnosticsOpen(true)}
              className="inline-flex items-center gap-2 text-xs text-[var(--muted)] underline-offset-4 hover:text-[var(--text)] hover:underline"
            >
              <ScrollText size={13} /> Logs &amp; diagnostics
            </button>
          </div>
        </div>
        <DiagnosticsDialog
          open={diagnosticsOpen}
          onClose={() => setDiagnosticsOpen(false)}
        />
      </main>
    )
  }

  return (
    <main className="min-h-screen bg-[var(--bg)] px-6 py-10 text-[var(--text)]">
      <div className="mx-auto w-full max-w-4xl">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b rule pb-6">
          <div>
            <div className="editorial-label">
              Offline LLM ·{' '}
              {isComplete ? 'Setup complete' : 'Private AI workspace'}
            </div>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">
              {isComplete
                ? 'Your private AI is ready.'
                : isFailed
                  ? 'Setup needs attention'
                  : STATE_LABEL[snapshot.state]}
            </h1>
            {isComplete && (
              <p className="mt-3 max-w-xl text-sm leading-6 text-[var(--muted)]">
                Everything is installed and running locally. Start chatting.
              </p>
            )}
            {!isComplete && (
              <p className="mt-2 max-w-xl text-sm leading-6 text-[var(--muted)]">
                {isFailed
                  ? (snapshot.error?.message ?? 'Setup stopped before finishing.')
                  : (snapshot.progress.message ||
                    'Preparing your local AI workspace…')}
              </p>
            )}
          </div>
          {!isComplete && (
            <div className="text-right">
              <div className="mono text-2xl font-semibold">
                {percentLabel(snapshot.overall_percent)}
              </div>
              <div className="editorial-label mt-1">Overall progress</div>
            </div>
          )}
        </div>

        {snapshot.recovery_notice && (
          <p
            role="status"
            className="mt-4 border rule bg-[var(--surface)] p-3 text-xs text-[var(--muted)]"
          >
            {snapshot.recovery_notice}
          </p>
        )}

        {isComplete ? (
          <div className="mt-8 grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,320px)]">
            <div>
              <h2 className="editorial-label">Readiness checks</h2>
              {snapshot.health ? (
                <div className="mt-3 border rule bg-[var(--surface)] p-4">
                  <HealthList checks={snapshot.health.checks} />
                </div>
              ) : (
                <p className="mt-2 text-xs text-[var(--muted)]">
                  Services are running. Health details are available in
                  diagnostics.
                </p>
              )}
              <div className="mt-6 flex flex-wrap items-center gap-4">
                <button
                  type="button"
                  onClick={onEnter}
                  className="inline-flex items-center gap-2 bg-[var(--accent)] px-5 py-3 text-sm font-medium text-[var(--bg)] hover:opacity-90"
                >
                  Start chatting <ArrowRight size={14} />
                </button>
                <button
                  type="button"
                  onClick={() => setDiagnosticsOpen(true)}
                  className="inline-flex items-center gap-2 text-xs text-[var(--muted)] hover:text-[var(--text)]"
                >
                  <ScrollText size={13} /> Logs &amp; diagnostics
                </button>
              </div>
            </div>
            <Card title="Workspace summary" icon={<ShieldCheck size={13} />}>
              <InfoRow label="Runtime">
                llama.cpp {snapshot.runtime?.release ?? '—'}{' '}
                {snapshot.runtime?.label ? `· ${snapshot.runtime.label}` : ''}
              </InfoRow>
              <InfoRow label="Chat model">
                {snapshot.models.chat?.display_name ??
                  snapshot.descriptors.chat.display_name}
              </InfoRow>
              <InfoRow label="Embedding model">
                {snapshot.models.embedding?.display_name ??
                  snapshot.descriptors.embedding.display_name}
              </InfoRow>
              <InfoRow label="Data directory">
                <span className="mono break-all">
                  {snapshot.paths.data_dir}
                </span>
              </InfoRow>
              <InfoRow label="Database">
                <span className="mono">
                  schema v{snapshot.database?.schema_version ?? '—'} ·{' '}
                  {snapshot.database?.integrity ?? '—'}
                </span>
              </InfoRow>
            </Card>
          </div>
        ) : (
          <>
            <div className="mt-6">
              <ProgressBar
                percent={snapshot.overall_percent}
                label="Overall setup progress"
              />
            </div>

            <div className="mt-8 grid gap-8 md:grid-cols-[minmax(0,280px)_minmax(0,1fr)]">
              <ol className="space-y-1" aria-label="Setup steps">
                {steps.map(([stepId, step]) => {
                  const active = step.status === 'active'
                  const failed = step.status === 'failed'
                  return (
                    <li
                      key={stepId}
                      className={`flex items-start gap-3 border-l-2 px-3 py-2.5 ${
                        active
                          ? 'border-[var(--accent)] bg-[var(--surface)]'
                          : failed
                            ? 'border-[var(--error)] bg-[var(--error)]/5'
                            : 'border-transparent'
                      }`}
                    >
                      <StepStatusIcon status={step.status} />
                      <div className="min-w-0">
                        <div
                          className={`text-xs ${
                            step.status === 'pending'
                              ? 'text-[var(--muted)]'
                              : 'text-[var(--text)]'
                          }`}
                        >
                          {step.label}
                        </div>
                        {step.message && active && (
                          <div className="mt-0.5 truncate text-[10px] text-[var(--muted)]">
                            {step.message}
                          </div>
                        )}
                      </div>
                    </li>
                  )
                })}
              </ol>

              <section className="min-w-0 border rule bg-[var(--surface)] p-5">
                <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                  <h2 className="editorial-label !text-[var(--text)]">
                    {isFailed ? 'Recovery' : 'Current step'}
                  </h2>
                  <div className="mono flex items-center gap-2 text-[10px] text-[var(--muted)]">
                    {snapshot.running && (
                      <LoaderCircle size={11} className="animate-spin" />
                    )}
                    {STATE_LABEL[snapshot.state]}
                  </div>
                </div>

                <ActiveStateDetail snapshot={snapshot} />

                {actionError && (
                  <p
                    role="alert"
                    className="mt-4 text-xs text-[var(--error)]"
                  >
                    {actionError}
                  </p>
                )}

                {isFailed && (
                  <div className="mt-5 flex flex-wrap items-center gap-3">
                    <button
                      type="button"
                      disabled={busy !== null}
                      onClick={() =>
                        void run('start', onStart)
                      }
                      className="inline-flex items-center gap-2 bg-[var(--accent)] px-4 py-2.5 text-xs font-medium text-[var(--bg)] hover:opacity-90 disabled:opacity-50"
                    >
                      {busy === 'start' ? (
                        <LoaderCircle size={13} className="animate-spin" />
                      ) : (
                        <RefreshCw size={13} />
                      )}
                      {isCancelled ? 'Resume setup' : 'Retry setup'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setDiagnosticsOpen(true)}
                      className="inline-flex items-center gap-2 border rule px-4 py-2.5 text-xs text-[var(--muted)] hover:text-[var(--text)]"
                    >
                      <ScrollText size={13} /> View logs
                    </button>
                    {onRetryConnection && (
                      <button
                        type="button"
                        onClick={onRetryConnection}
                        className="text-xs text-[var(--muted)] underline-offset-4 hover:underline"
                      >
                        Refresh status
                      </button>
                    )}
                  </div>
                )}
              </section>
            </div>

            <AvailableDetails snapshot={snapshot} />

            <div className="mt-8 flex flex-wrap items-center justify-between gap-3 border-t rule pt-4">
              <div className="flex items-center gap-2 mono text-[10px] text-[var(--muted)]">
                {isFailed ? (
                  <AlertTriangle size={12} className="text-[var(--warning)]" />
                ) : (
                  <ShieldCheck size={12} className="text-[var(--success)]" />
                )}
                {isFailed
                  ? 'Verified files and partial downloads are kept for the next attempt.'
                  : 'Downloads resume automatically from saved partial files.'}
              </div>
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => setDiagnosticsOpen(true)}
                  className="inline-flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-[var(--muted)] hover:text-[var(--text)]"
                >
                  <ScrollText size={12} /> Logs &amp; diagnostics
                </button>
                {snapshot.cancellable && (
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => void run('cancel', onCancel)}
                    className="border rule px-3 py-1.5 text-[10px] uppercase tracking-wider text-[var(--muted)] hover:text-[var(--text)] disabled:opacity-50"
                  >
                    {busy === 'cancel' ? 'Cancelling…' : 'Cancel setup'}
                  </button>
                )}
              </div>
            </div>
          </>
        )}
      </div>

      <DiagnosticsDialog
        open={diagnosticsOpen}
        onClose={() => setDiagnosticsOpen(false)}
      />
    </main>
  )
}
