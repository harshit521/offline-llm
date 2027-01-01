import { useCallback, useEffect, useRef, useState } from 'react'
import { LoaderCircle, RefreshCw, ScrollText } from 'lucide-react'

import { configureApiUrl } from '@/lib/api'
import {
  getBackendConnection,
  isDesktopShell,
  startSetup,
  cancelSetup,
  subscribeSetup,
  type BackendConnectionInfo,
} from '@/lib/desktop'
import type { SetupSnapshot } from '@/types'
import { DiagnosticsDialog } from './DiagnosticsDialog'
import { SetupWizard } from './SetupWizard'

/**
 * Boots the Tauri desktop shell before the main UI renders.
 *
 * The browser/Vite development build is untouched: `isDesktopShell()` is false
 * and children render immediately. Inside Tauri, this first waits for the
 * Rust shell to report the loopback API address, then follows the persistent
 * setup state from the backend. The setup wizard only appears while setup is
 * incomplete, failed, or when a first-run completion just happened.
 */
export function DesktopGate({ children }: { children: React.ReactNode }) {
  if (!isDesktopShell()) return <>{children}</>
  return <DesktopGateInner>{children}</DesktopGateInner>
}

function DesktopGateInner({ children }: { children: React.ReactNode }) {
  const [connection, setConnection] = useState<BackendConnectionInfo | null>(
    null,
  )
  const [connectionError, setConnectionError] = useState('')
  const [snapshot, setSnapshot] = useState<SetupSnapshot | null>(null)
  const [completedNow, setCompletedNow] = useState(false)
  const [entered, setEntered] = useState(false)
  const [retryTick, setRetryTick] = useState(0)
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false)
  const [connectionIssue, setConnectionIssue] = useState(false)

  const previousState = useRef<SetupSnapshot['state'] | null>(null)
  const firstSnapshot = useRef(true)

  useEffect(() => {
    let cancelled = false
    let unsubscribe: (() => void) | undefined

    setConnectionError('')
    getBackendConnection()
      .then((info) => {
        if (cancelled) return
        configureApiUrl(info.api_url)
        setConnection(info)
        unsubscribe = subscribeSetup(
          (next) => {
            if (cancelled) return
            setSnapshot(next)
            if (firstSnapshot.current) {
              firstSnapshot.current = false
              previousState.current = next.state
              return
            }
            if (
              next.state === 'COMPLETED' &&
              previousState.current !== 'COMPLETED'
            ) {
              setCompletedNow(true)
            }
            previousState.current = next.state
          },
          (issue) => {
            if (!cancelled) setConnectionIssue(issue)
          },
        )
      })
      .catch((error: unknown) => {
        if (cancelled) return
        setConnectionError(
          error instanceof Error
            ? error.message
            : 'Could not reach the local backend.',
        )
      })

    return () => {
      cancelled = true
      unsubscribe?.()
    }
  }, [retryTick])

  // When the app was already set up on a previous launch, restore services
  // silently and enter the workspace once they are ready.
  useEffect(() => {
    if (
      snapshot?.state === 'COMPLETED' &&
      !completedNow &&
      snapshot.services_ready
    ) {
      setEntered(true)
    }
  }, [snapshot, completedNow])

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

  const handleStart = useCallback(async () => {
    const next = await startSetup()
    setSnapshot(next)
  }, [])

  const handleCancel = useCallback(async () => {
    const next = await cancelSetup()
    setSnapshot(next)
  }, [])

  const retryConnection = useCallback(() => {
    firstSnapshot.current = true
    previousState.current = null
    setRetryTick((value) => value + 1)
  }, [])

  if (connectionError) {
    return (
      <main className="grid min-h-screen place-items-center bg-[var(--bg)] px-6 text-[var(--text)]">
        <div className="w-full max-w-md border rule bg-[var(--surface)] p-6">
          <div className="editorial-label">Offline LLM</div>
          <h1 className="mt-2 text-xl font-semibold">
            The local backend did not start.
          </h1>
          <p role="alert" className="mt-3 text-sm text-[var(--error)]">
            {connectionError}
          </p>
          <p className="mt-2 text-xs leading-5 text-[var(--muted)]">
            The backend runs only on this computer. Check the application logs
            for details, then try starting it again.
          </p>
          <div className="mt-5 flex items-center gap-3">
            <button
              type="button"
              onClick={retryConnection}
              className="inline-flex items-center gap-2 bg-[var(--accent)] px-4 py-2.5 text-xs font-medium text-[var(--bg)]"
            >
              <RefreshCw size={13} /> Retry connection
            </button>
            <button
              type="button"
              onClick={() => setDiagnosticsOpen(true)}
              className="inline-flex items-center gap-2 text-xs text-[var(--muted)] hover:text-[var(--text)]"
            >
              <ScrollText size={13} /> Logs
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

  if (!connection || !snapshot) {
    return (
      <main className="grid min-h-screen place-items-center bg-[var(--bg)] text-[var(--text)]">
        <div className="text-center">
          <LoaderCircle
            size={20}
            className="mx-auto animate-spin text-[var(--accent)]"
          />
          <p className="mt-4 text-sm">Starting your local workspace…</p>
          <p className="mt-1 text-[10px] text-[var(--muted)]">
            Connecting to the backend on this device
          </p>
        </div>
      </main>
    )
  }

  if (entered) return <>{children}</>

  if (snapshot.state === 'COMPLETED' && !completedNow) {
    return (
      <main className="grid min-h-screen place-items-center bg-[var(--bg)] px-6 text-[var(--text)]">
        <div className="w-full max-w-md text-center">
          <LoaderCircle
            size={20}
            className="mx-auto animate-spin text-[var(--accent)]"
          />
          <h1 className="mt-4 text-lg font-semibold">
            Starting your private AI…
          </h1>
          <p className="mt-2 text-xs leading-5 text-[var(--muted)]">
            {snapshot.bootstrapping || snapshot.progress.message
              ? snapshot.progress.message
              : 'Loading your local models and services.'}
          </p>
          {connectionIssue && (
            <p className="mt-3 text-xs text-[var(--warning)]">
              Reconnecting to the local backend…
            </p>
          )}
          <button
            type="button"
            onClick={() => setDiagnosticsOpen(true)}
            className="mt-5 inline-flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-[var(--muted)] hover:text-[var(--text)]"
          >
            <ScrollText size={12} /> Logs &amp; diagnostics
          </button>
        </div>
        <DiagnosticsDialog
          open={diagnosticsOpen}
          onClose={() => setDiagnosticsOpen(false)}
        />
      </main>
    )
  }

  return (
    <>
      <SetupWizard
        snapshot={snapshot}
        onStart={handleStart}
        onCancel={handleCancel}
        onEnter={() => setEntered(true)}
        onRetryConnection={retryConnection}
      />
      {connectionIssue && (
        <div
          role="status"
          className="fixed bottom-4 left-1/2 z-40 -translate-x-1/2 border rule bg-[var(--surface)] px-3 py-2 text-[10px] text-[var(--muted)] shadow"
        >
          Reconnecting to the local backend…
        </div>
      )}
    </>
  )
}

export type { BackendConnectionInfo }
