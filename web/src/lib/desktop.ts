import { getApiUrl } from '@/lib/api'
import type {
  DesktopDiagnostics,
  DesktopInfo,
  SetupSnapshot,
} from '@/types'

export interface BackendConnectionInfo {
  api_url: string
  data_dir: string
  logs_path: string
  app_version: string
}

export interface DesktopUpdateInfo {
  version: string
  currentVersion: string
  notes: string | null
  date: string | null
}

export interface DesktopUpdateConfig {
  enabled: boolean
  reason: string | null
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: unknown
  }
}

/** True only inside the Tauri desktop shell (false in browser/tests). */
export function isDesktopShell(): boolean {
  return typeof window !== 'undefined' && Boolean(window.__TAURI_INTERNALS__)
}

/** Ask the Rust shell for the loopback API address it spawned. */
export async function getBackendConnection(): Promise<BackendConnectionInfo> {
  if (!isDesktopShell()) {
    return {
      api_url: getApiUrl(),
      data_dir: '',
      logs_path: '',
      app_version: '1.0.0',
    }
  }
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<BackendConnectionInfo>('get_backend_info')
}

export async function requestBackendShutdown(): Promise<void> {
  if (!isDesktopShell()) return
  try {
    await fetch(`${getApiUrl()}/api/desktop/shutdown`, { method: 'POST' })
  } catch {
    // Best effort: the Rust shell also terminates the sidecar directly.
  }
}

async function desktopRequest<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const response = await fetch(`${getApiUrl()}${path}`, init)
  if (!response.ok) {
    let detail = `Backend returned HTTP ${response.status}`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      // Keep the status fallback.
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

export function getDesktopInfo(): Promise<DesktopInfo> {
  return desktopRequest<DesktopInfo>('/api/desktop/info')
}

export function getSetupStatus(): Promise<SetupSnapshot> {
  return desktopRequest<SetupSnapshot>('/api/desktop/setup')
}

export function startSetup(): Promise<SetupSnapshot> {
  return desktopRequest<SetupSnapshot>('/api/desktop/setup/start', {
    method: 'POST',
  })
}

export function cancelSetup(): Promise<SetupSnapshot> {
  return desktopRequest<SetupSnapshot>('/api/desktop/setup/cancel', {
    method: 'POST',
  })
}

export function getDesktopDiagnostics(): Promise<DesktopDiagnostics> {
  return desktopRequest<DesktopDiagnostics>('/api/desktop/diagnostics')
}

/**
 * Subscribe to backend setup snapshots over SSE. Returns an unsubscribe
 * function. Falls back to polling in environments without EventSource.
 */
export function subscribeSetup(
  onSnapshot: (snapshot: SetupSnapshot) => void,
  onConnectionIssue?: (issue: boolean) => void,
): () => void {
  if (typeof EventSource === 'undefined') {
    let stopped = false
    const poll = async () => {
      if (stopped) return
      try {
        const snapshot = await getSetupStatus()
        if (!stopped) {
          onSnapshot(snapshot)
          onConnectionIssue?.(false)
        }
      } catch {
        if (!stopped) onConnectionIssue?.(true)
      }
    }
    void poll()
    const timer = window.setInterval(() => void poll(), 400)
    return () => {
      stopped = true
      window.clearInterval(timer)
    }
  }

  const source = new EventSource(`${getApiUrl()}/api/desktop/setup/events`)
  source.onmessage = (event) => {
    try {
      const snapshot = JSON.parse(event.data as string) as SetupSnapshot
      if (snapshot && typeof snapshot.state === 'string') {
        onSnapshot(snapshot)
        onConnectionIssue?.(false)
      }
    } catch {
      // Ignore malformed heartbeat/event frames.
    }
  }
  source.onopen = () => onConnectionIssue?.(false)
  source.onerror = () => onConnectionIssue?.(true)
  return () => source.close()
}

/* --------------------------------------------------------------------------
 * Application updates (Tauri updater plugin)
 * ------------------------------------------------------------------------ */

export async function getUpdateConfig(): Promise<DesktopUpdateConfig> {
  if (!isDesktopShell()) {
    return {
      enabled: false,
      reason: 'Updates are only available in the desktop app.',
    }
  }
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<DesktopUpdateConfig>('get_update_config')
}

export async function checkForDesktopUpdate(): Promise<DesktopUpdateInfo | null> {
  if (!isDesktopShell()) return null
  const { check } = await import('@tauri-apps/plugin-updater')
  const update = await check()
  if (!update) return null
  return {
    version: update.version,
    currentVersion: update.currentVersion,
    notes: update.body ?? null,
    date: update.date ?? null,
  }
}

export async function downloadAndInstallUpdate(
  onProgress: (downloaded: number, total: number | null) => void,
): Promise<void> {
  const { check } = await import('@tauri-apps/plugin-updater')
  const update = await check()
  if (!update) throw new Error('No update is available.')
  let downloaded = 0
  let contentLength: number | null = null
  await update.downloadAndInstall((event) => {
    if (event.event === 'Started') {
      contentLength = event.data.contentLength ?? null
      onProgress(0, contentLength)
    } else if (event.event === 'Progress') {
      downloaded += event.data.chunkLength
      onProgress(downloaded, contentLength)
    } else if (event.event === 'Finished') {
      onProgress(contentLength ?? downloaded, contentLength)
    }
  })
  if (!isDesktopShell()) return
  try {
    const { relaunch } = await import('@tauri-apps/plugin-process')
    await relaunch()
  } catch {
    // The update is installed; the user can restart manually if relaunch is
    // unavailable in a development build.
  }
}
