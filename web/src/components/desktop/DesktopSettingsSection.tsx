import { useEffect, useState } from 'react'
import {
  Download,
  LoaderCircle,
  RefreshCw,
  ScrollText,
  Server,
} from 'lucide-react'

import {
  checkForDesktopUpdate,
  downloadAndInstallUpdate,
  getDesktopInfo,
  getUpdateConfig,
  isDesktopShell,
  type DesktopUpdateConfig,
  type DesktopUpdateInfo,
} from '@/lib/desktop'
import type { DesktopInfo } from '@/types'
import { DiagnosticsDialog } from './DiagnosticsDialog'
import { formatBytes } from './format'

function Row({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="flex items-start justify-between gap-5 border-b rule py-4">
      <span className="shrink-0 text-sm">{label}</span>
      <span className="min-w-0 text-right text-xs">{children}</span>
    </div>
  )
}

/**
 * Desktop-only settings and diagnostics: installed runtime, model metadata,
 * data locations, logs, and signed application updates. Rendered only inside
 * the Tauri shell so the browser app and its existing tests are unchanged.
 */
export function DesktopSettingsSection() {
  const [info, setInfo] = useState<DesktopInfo | null>(null)
  const [loadError, setLoadError] = useState('')
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false)
  const [updateConfig, setUpdateConfig] = useState<DesktopUpdateConfig | null>(
    null,
  )
  const [update, setUpdate] = useState<DesktopUpdateInfo | null>(null)
  const [updateChecked, setUpdateChecked] = useState(false)
  const [checkingUpdate, setCheckingUpdate] = useState(false)
  const [installing, setInstalling] = useState(false)
  const [updateError, setUpdateError] = useState('')
  const [updateProgress, setUpdateProgress] = useState<{
    downloaded: number
    total: number | null
  } | null>(null)

  useEffect(() => {
    if (!isDesktopShell()) return
    let cancelled = false
    getDesktopInfo()
      .then((result) => {
        if (!cancelled) setInfo(result)
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setLoadError(
            error instanceof Error
              ? error.message
              : 'Could not load desktop diagnostics.',
          )
        }
      })
    getUpdateConfig()
      .then((result) => {
        if (!cancelled) setUpdateConfig(result)
      })
      .catch(() => {
        if (!cancelled) {
          setUpdateConfig({
            enabled: false,
            reason: 'Could not determine update configuration.',
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  if (!isDesktopShell()) return null

  const checkUpdate = async () => {
    setCheckingUpdate(true)
    setUpdateError('')
    setUpdate(null)
    try {
      const result = await checkForDesktopUpdate()
      setUpdate(result)
      setUpdateChecked(true)
    } catch (error) {
      setUpdateError(
        error instanceof Error
          ? error.message
          : 'Could not check for updates.',
      )
    } finally {
      setCheckingUpdate(false)
    }
  }

  const installUpdate = async () => {
    setInstalling(true)
    setUpdateError('')
    try {
      await downloadAndInstallUpdate((downloaded, total) =>
        setUpdateProgress({ downloaded, total }),
      )
    } catch (error) {
      setUpdateError(
        error instanceof Error ? error.message : 'Could not install the update.',
      )
      setInstalling(false)
    }
  }

  return (
    <section className="mt-12">
      <div className="editorial-label mb-2">Desktop app</div>

      {loadError && (
        <p role="alert" className="text-xs text-[var(--error)]">
          {loadError}
        </p>
      )}
      {!info && !loadError && (
        <div className="flex items-center gap-2 text-xs text-[var(--muted)]">
          <LoaderCircle size={13} className="animate-spin" /> Reading desktop
          status…
        </div>
      )}

      {info && (
        <>
          <Row label="Application version">
            <span className="mono">v{info.app_version}</span>
          </Row>
          <Row label="Local backend">
            <span className="mono">
              PID {info.pid} · loopback port {info.backend_port}
            </span>
          </Row>
          <Row label="Installed runtime">
            {info.runtime.installed ? (
              <span className="mono">
                llama.cpp {info.runtime.version ?? '—'}
                {info.runtime.label ? ` · ${info.runtime.label}` : ''}
              </span>
            ) : (
              <span className="text-[var(--muted)]">Not installed</span>
            )}
          </Row>
          <Row label="Chat model">
            <div>
              <div>{info.models.chat.display_name}</div>
              <div className="mono mt-1 break-all text-[10px] text-[var(--muted)]">
                {info.models.chat.repo_id} · {info.models.chat.quant} ·{' '}
                {formatBytes(info.models.chat.size)}
              </div>
            </div>
          </Row>
          <Row label="Embedding model">
            <div>
              <div>{info.models.embedding.display_name}</div>
              <div className="mono mt-1 break-all text-[10px] text-[var(--muted)]">
                {info.models.embedding.repo_id} · {info.models.embedding.quant}{' '}
                · {formatBytes(info.models.embedding.size)}
              </div>
            </div>
          </Row>
          <Row label="Data directory">
            <span className="mono break-all">{info.data_dir}</span>
          </Row>
          <Row label="Models directory">
            <span className="mono break-all">{info.paths.models_dir}</span>
          </Row>
          <Row label="Database">
            <span className="mono break-all">{info.paths.database}</span>
          </Row>
          <Row label="Logs directory">
            <span className="mono break-all">{info.paths.logs_dir}</span>
          </Row>
        </>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={() => setDiagnosticsOpen(true)}
          className="inline-flex items-center gap-2 border rule px-3 py-2 text-[10px] uppercase tracking-wider hover:border-[var(--accent)]"
        >
          <ScrollText size={12} /> Open logs &amp; diagnostics
        </button>
      </div>

      <div className="mt-8 border rule bg-[var(--surface)] p-5">
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold">
              <Server size={14} /> Application updates
            </div>
            <p className="mt-1 max-w-xl text-xs leading-5 text-[var(--muted)]">
              Updates replace the app and runtime only after verifying the
              release signature. Conversations, documents, and downloaded
              models stay in your data directory.
            </p>
          </div>
          <button
            type="button"
            disabled={
              checkingUpdate || installing || !updateConfig?.enabled
            }
            onClick={() => void checkUpdate()}
            className="inline-flex shrink-0 items-center gap-2 border rule bg-[var(--bg)] px-3 py-2 text-[10px] uppercase tracking-wider hover:border-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {checkingUpdate ? (
              <LoaderCircle size={12} className="animate-spin" />
            ) : (
              <RefreshCw size={12} />
            )}
            Check for updates
          </button>
        </div>

        {updateConfig && !updateConfig.enabled && (
          <p className="mt-3 text-xs text-[var(--muted)]">
            {updateConfig.reason ??
              'Updates are not configured in this build.'}
          </p>
        )}
        {updateError && (
          <p role="alert" className="mt-3 text-xs text-[var(--error)]">
            {updateError}
          </p>
        )}
        {updateChecked && !update && !updateError && (
          <p role="status" className="mt-3 text-xs text-[var(--muted)]">
            You are running the latest version.
          </p>
        )}
        {update && (
          <div className="mt-4 border-t rule pt-4">
            <div className="text-sm font-medium">
              Version {update.version} is available
            </div>
            <div className="mono mt-1 text-[10px] text-[var(--muted)]">
              Installed {update.currentVersion}
              {update.date ? ` · published ${update.date}` : ''}
            </div>
            {update.notes && (
              <p className="mt-2 whitespace-pre-wrap text-xs leading-5 text-[var(--muted)]">
                {update.notes}
              </p>
            )}
            {updateProgress && (
              <div className="mono mt-3 text-[10px] text-[var(--muted)]">
                Downloaded {formatBytes(updateProgress.downloaded)} /{' '}
                {formatBytes(updateProgress.total)}
              </div>
            )}
            <button
              type="button"
              disabled={installing}
              onClick={() => void installUpdate()}
              className="mt-3 inline-flex items-center gap-2 bg-[var(--accent)] px-4 py-2 text-xs font-medium text-[var(--bg)] disabled:opacity-50"
            >
              {installing ? (
                <LoaderCircle size={13} className="animate-spin" />
              ) : (
                <Download size={13} />
              )}
              {installing ? 'Installing update…' : 'Download & install update'}
            </button>
          </div>
        )}
      </div>

      <DiagnosticsDialog
        open={diagnosticsOpen}
        onClose={() => setDiagnosticsOpen(false)}
      />
    </section>
  )
}
