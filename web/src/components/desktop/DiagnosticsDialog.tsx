import { useEffect, useState } from 'react'
import { Copy, Download, LoaderCircle, X } from 'lucide-react'

import { getDesktopDiagnostics } from '@/lib/desktop'
import type { DesktopDiagnostics } from '@/types'

export function DiagnosticsDialog({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const [diagnostics, setDiagnostics] = useState<DesktopDiagnostics | null>(null)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (!open) return
    let cancelled = false
    setError('')
    getDesktopDiagnostics()
      .then((result) => {
        if (!cancelled) setDiagnostics(result)
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : 'Could not load diagnostics.')
        }
      })
    return () => {
      cancelled = true
    }
  }, [open])

  if (!open) return null

  const reportText = diagnostics ? JSON.stringify(diagnostics, null, 2) : ''

  const copy = async () => {
    if (!diagnostics) return
    try {
      await navigator.clipboard.writeText(reportText)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  const download = () => {
    if (!diagnostics) return
    const blob = new Blob([reportText], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'offline-llm-diagnostics.json'
    anchor.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Diagnostics"
      className="fixed inset-0 z-50 grid place-items-center bg-black/50 p-4"
    >
      <div className="flex max-h-[88vh] w-full max-w-3xl flex-col border rule bg-[var(--bg)] shadow-2xl">
        <div className="flex items-center justify-between border-b rule px-5 py-3">
          <div>
            <div className="editorial-label">Local diagnostics</div>
            <div className="mt-1 text-sm font-semibold">Logs &amp; setup report</div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close diagnostics"
            className="grid h-8 w-8 place-items-center text-[var(--muted)] hover:text-[var(--text)]"
          >
            <X size={16} />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-auto p-5">
          {!diagnostics && !error && (
            <div className="flex items-center gap-2 text-xs text-[var(--muted)]">
              <LoaderCircle size={14} className="animate-spin" /> Collecting local logs…
            </div>
          )}
          {error && (
            <p role="alert" className="text-xs text-[var(--error)]">
              {error}
            </p>
          )}
          {diagnostics && (
            <div className="space-y-5">
              <div className="grid gap-px border border-[var(--border)] bg-[var(--border)] sm:grid-cols-3">
                <div className="bg-[var(--bg)] p-3">
                  <div className="editorial-label">Application</div>
                  <div className="mono mt-1 text-xs">v{diagnostics.app_version}</div>
                </div>
                <div className="bg-[var(--bg)] p-3">
                  <div className="editorial-label">Setup state</div>
                  <div className="mono mt-1 text-xs">{diagnostics.setup.state}</div>
                </div>
                <div className="bg-[var(--bg)] p-3">
                  <div className="editorial-label">Data directory</div>
                  <div className="mono mt-1 break-all text-[10px]">{diagnostics.data_dir}</div>
                </div>
              </div>

              {diagnostics.setup.error && (
                <div className="border rule p-4 text-xs">
                  <div className="editorial-label mb-2">Last setup error</div>
                  <div className="text-[var(--error)]">{diagnostics.setup.error.message}</div>
                  {diagnostics.setup.error.hint && (
                    <div className="mt-2 text-[var(--muted)]">{diagnostics.setup.error.hint}</div>
                  )}
                </div>
              )}

              {diagnostics.logs.length === 0 && (
                <p className="text-xs text-[var(--muted)]">
                  No service logs have been written yet.
                </p>
              )}
              {diagnostics.logs.map((log) => (
                <div key={log.path}>
                  <div className="mb-2 flex items-center justify-between">
                    <span className="editorial-label">{log.name}</span>
                    <span className="mono text-[10px] text-[var(--muted)]">
                      {log.path}
                    </span>
                  </div>
                  <pre className="mono max-h-52 overflow-auto whitespace-pre-wrap border rule bg-[var(--surface)] p-3 text-[10px] leading-5">
                    {log.tail || '(empty log)'}
                  </pre>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="flex items-center justify-between gap-3 border-t rule px-5 py-3">
          <span className="text-[10px] text-[var(--muted)]">
            Diagnostics stay on this device unless you copy them.
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void copy()}
              disabled={!diagnostics}
              className="flex items-center gap-2 border rule px-3 py-2 text-[10px] uppercase tracking-wider disabled:opacity-40"
            >
              <Copy size={12} /> {copied ? 'Copied' : 'Copy'}
            </button>
            <button
              type="button"
              onClick={download}
              disabled={!diagnostics}
              className="flex items-center gap-2 border rule px-3 py-2 text-[10px] uppercase tracking-wider disabled:opacity-40"
            >
              <Download size={12} /> Download JSON
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
