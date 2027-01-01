import { useCallback, useEffect, useRef, useState } from 'react'
import {
  FilePlus2,
  Trash2,
  RotateCcw,
  Eye,
  X,
  LoaderCircle,
} from 'lucide-react'

import {
  clearAllDocuments,
  deleteDocument,
  getDocument,
  getEmbeddingStatus,
  listDocuments,
  reindexDocument,
  reindexStaleDocuments,
  setDocumentEnabled,
  uploadDocument,
} from '@/lib/api'
import type {
  DocumentDetail,
  DocumentRecord,
  EmbeddingStatus,
} from '@/types'
import { PageHeader } from '@/components/ui/PageHeader'

const ACCEPT = '.pdf,.txt,.docx,.md'
const POLL_MS = 1500

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function formatAdded(iso: string | null): string {
  if (!iso) return '—'
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

function messageOf(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

export default function Documents() {
  const [docs, setDocs] = useState<DocumentRecord[]>([])
  const [loaded, setLoaded] = useState(false)
  const [embedding, setEmbedding] = useState<EmbeddingStatus | null>(null)
  const [uploading, setUploading] = useState(false)
  const [bulkBusy, setBulkBusy] = useState(false)
  const [notice, setNotice] = useState<{
    kind: 'success' | 'error'
    text: string
  } | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<DocumentDetail | null>(null)
  const openedFromUrl = useRef(false)

  const refresh = useCallback(async () => {
    try {
      setDocs(await listDocuments())
    } catch (error) {
      setNotice({
        kind: 'error',
        text: messageOf(error, 'Could not load documents.'),
      })
    } finally {
      setLoaded(true)
    }
  }, [])

  useEffect(() => {
    void refresh()
    getEmbeddingStatus()
      .then(setEmbedding)
      .catch(() => undefined)
  }, [refresh])

  // Citation links from the chat workspace open a document in its preview.
  useEffect(() => {
    if (!loaded || openedFromUrl.current) return
    const openId = new URLSearchParams(window.location.search).get('open')
    if (!openId) {
      openedFromUrl.current = true
      return
    }
    if (docs.some((doc) => doc.id === openId)) {
      openedFromUrl.current = true
      setSelectedId(openId)
    }
  }, [loaded, docs])

  // Poll while anything is still being indexed.
  const processing = docs.some((doc) => doc.status === 'PROCESSING')
  useEffect(() => {
    if (!processing) return
    const timer = setInterval(() => void refresh(), POLL_MS)
    return () => clearInterval(timer)
  }, [processing, refresh])

  // Load the chunk preview for the open document (and refresh it when the
  // document finishes indexing or is re-indexed).
  const selected = docs.find((doc) => doc.id === selectedId) ?? null
  const selectedStatus = selected?.status
  useEffect(() => {
    if (!selectedId || selectedStatus === 'PROCESSING') return
    let cancelled = false
    getDocument(selectedId, 6)
      .then((result) => {
        if (!cancelled) setDetail(result)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [selectedId, selectedStatus])

  const upload = async (files: File[]) => {
    if (files.length === 0) return
    setUploading(true)
    setNotice(null)

    const failures: string[] = []
    for (const file of files) {
      try {
        await uploadDocument(file)
      } catch (error) {
        failures.push(`${file.name}: ${messageOf(error, 'upload failed')}`)
      }
    }

    setUploading(false)
    if (failures.length > 0) {
      setNotice({ kind: 'error', text: failures.join(' · ') })
    }
    await refresh()
  }

  const onPick = (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? [])
    event.target.value = ''
    void upload(files)
  }

  const onDrop = (event: React.DragEvent<HTMLLabelElement>) => {
    event.preventDefault()
    void upload(Array.from(event.dataTransfer.files))
  }

  const act = async (action: () => Promise<unknown>, fallback: string) => {
    setNotice(null)
    try {
      await action()
    } catch (error) {
      setNotice({ kind: 'error', text: messageOf(error, fallback) })
    }
    await refresh()
  }

  const staleCount = docs.filter((doc) => doc.stale).length

  const reindexStale = async () => {
    setBulkBusy(true)
    setNotice(null)
    try {
      const result = await reindexStaleDocuments()
      const skipped =
        result.skipped.length > 0
          ? ` ${result.skipped.length} skipped because the original file is missing.`
          : ''
      setNotice({
        kind: 'success',
        text:
          result.reindexed === 1
            ? `Re-indexing 1 stale document.${skipped}`
            : `Re-indexing ${result.reindexed} stale documents.${skipped}`,
      })
    } catch (error) {
      setNotice({
        kind: 'error',
        text: messageOf(error, 'Could not re-index stale documents.'),
      })
    } finally {
      setBulkBusy(false)
      await refresh()
    }
  }

  const clearAll = async () => {
    if (
      !window.confirm(
        `Delete all ${docs.length} documents, their stored originals, and their indexed vectors? This cannot be undone.`,
      )
    ) {
      return
    }
    setBulkBusy(true)
    setNotice(null)
    try {
      const result = await clearAllDocuments()
      setSelectedId(null)
      setDetail(null)
      setNotice({
        kind: 'success',
        text:
          result.deleted === 1
            ? 'Deleted 1 document.'
            : `Deleted ${result.deleted} documents.`,
      })
    } catch (error) {
      setNotice({
        kind: 'error',
        text: messageOf(error, 'Could not clear documents.'),
      })
    } finally {
      setBulkBusy(false)
      await refresh()
    }
  }

  const remove = (doc: DocumentRecord) => {
    if (
      !window.confirm(
        `Delete "${doc.name}" and its index? The stored original is removed too.`,
      )
    ) {
      return
    }
    if (selectedId === doc.id) {
      setSelectedId(null)
      setDetail(null)
    }
    void act(() => deleteDocument(doc.id), 'Could not delete the document.')
  }

  const open = (doc: DocumentRecord) => {
    setDetail(null)
    setSelectedId(doc.id)
  }

  const close = () => {
    setSelectedId(null)
    setDetail(null)
  }

  return (
    <div>
      <PageHeader
        eyebrow="Knowledge base"
        title="DOCUMENTS"
        subtitle="Local knowledge base — files are indexed on this device."
        action={
          <label className="flex cursor-pointer items-center gap-2 border rule px-3 py-2 text-[10px] uppercase tracking-wider hover:bg-[var(--surface)]">
            <FilePlus2 size={14} />
            Add document

            <input
              type="file"
              multiple
              className="hidden"
              accept={ACCEPT}
              onChange={onPick}
            />
          </label>
        }
      />

      <div className="px-7 py-8 lg:px-10">
        {embedding && (
          <div
            aria-label="Embedding status"
            className="mb-5 border rule bg-[var(--surface)] px-5 py-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="editorial-label">Embedding model</span>
              <span
                className={`mono text-[10px] ${
                  embedding.configured
                    ? 'text-[var(--success)]'
                    : 'text-[var(--warning)]'
                }`}
              >
                {embedding.configured ? 'CONFIGURED' : 'NOT CONFIGURED'} ·{' '}
                {embedding.status.toUpperCase()}
              </span>
            </div>
            <div className="mt-2 mono text-xs">
              {embedding.configured_model ?? embedding.model ?? 'None'}
            </div>
          </div>
        )}

        {embedding && !embedding.configured && (
          <p
            role="alert"
            className="mb-5 border rule bg-[var(--surface)] px-5 py-4 text-xs text-[var(--warning)]"
          >
            No embedding model is configured, so documents cannot be indexed
            yet. Put a GGUF embedding model in the models folder and set
            EMBEDDING_MODEL_FILE in api/.env.
          </p>
        )}

        {embedding?.error && (
          <p
            role="alert"
            className="mb-5 border rule bg-[var(--surface)] px-5 py-4 text-xs text-[var(--error)]"
          >
            Embedding server error: {embedding.error}
          </p>
        )}

        {embedding && embedding.warnings.length > 0 && (
          <p
            role="note"
            className="mb-5 border rule bg-[var(--surface)] px-5 py-4 text-xs text-[var(--warning)]"
          >
            {embedding.warnings.join(' ')}
          </p>
        )}

        {/* Upload area */}
        <label
          className="flex cursor-pointer items-center justify-between border rule bg-[var(--surface)] px-5 py-5 hover:bg-[var(--surface-2)]"
          onDragOver={(event) => event.preventDefault()}
          onDrop={onDrop}
        >
          <div>
            <div className="text-sm font-semibold">
              Drop files here or browse
            </div>

            <div className="mt-1 mono text-[10px] text-[var(--muted)]">
              PDF / TXT / DOCX / MD
            </div>
          </div>

          <span className="editorial-label">
            {uploading ? 'UPLOADING…' : '+ ADD DOCUMENT'}
          </span>

          <input
            type="file"
            multiple
            className="hidden"
            accept={ACCEPT}
            onChange={onPick}
          />
        </label>

        {notice && (
          <p
            role="status"
            className={`mt-4 text-xs ${
              notice.kind === 'success'
                ? 'text-[var(--success)]'
                : 'text-[var(--error)]'
            }`}
          >
            {notice.text}
          </p>
        )}

        {docs.length > 0 && (
          <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
            <div className="mono text-[10px] text-[var(--muted)]">
              {docs.length} DOCUMENTS
              {staleCount > 0 ? ` · ${staleCount} STALE` : ''}
            </div>

            <div className="flex flex-wrap gap-2">
              {staleCount > 0 && (
                <button
                  onClick={() => void reindexStale()}
                  disabled={bulkBusy}
                  className="flex items-center gap-2 border rule px-3 py-2 text-[10px] uppercase tracking-wider hover:bg-[var(--surface)] disabled:opacity-40"
                >
                  <RotateCcw size={13} />
                  Re-index stale ({staleCount})
                </button>
              )}

              <button
                onClick={() => void clearAll()}
                disabled={bulkBusy}
                className="flex items-center gap-2 border rule px-3 py-2 text-[10px] uppercase tracking-wider text-[var(--error)] hover:bg-[var(--surface)] disabled:opacity-40"
              >
                <Trash2 size={13} />
                Clear all documents
              </button>
            </div>
          </div>
        )}

        {/* Documents table */}
        <div className="mt-9 overflow-x-auto">
          <table className="w-full min-w-[760px] border-collapse text-left text-xs">
            <thead>
              <tr className="border-b rule">
                <th className="pb-3 font-normal editorial-label">Name</th>
                <th className="pb-3 font-normal editorial-label">Type</th>
                <th className="pb-3 font-normal editorial-label">Size</th>
                <th className="pb-3 font-normal editorial-label">Status</th>
                <th className="pb-3 font-normal editorial-label">Added</th>
                <th />
              </tr>
            </thead>

            <tbody>
              {docs.map((d, i) => (
                <tr
                  key={d.id}
                  className="group border-b rule hover:bg-[var(--surface)]"
                >
                  <td className="py-4">
                    <button
                      onClick={() => open(d)}
                      className="flex items-center gap-3 text-left"
                    >
                      <span className="mono text-[10px] text-[var(--muted)]">
                        {String(i + 1).padStart(2, '0')}
                      </span>

                      <span
                        className={`font-medium ${
                          d.enabled ? '' : 'text-[var(--muted)] line-through'
                        }`}
                      >
                        {d.name}
                      </span>
                    </button>
                  </td>

                  <td className="py-4 mono text-[10px] text-[var(--muted)]">
                    {d.type}
                  </td>

                  <td className="py-4 mono text-[10px] text-[var(--muted)]">
                    {formatBytes(d.size)}
                  </td>

                  <td className="py-4">
                    <span
                      title={d.error ?? undefined}
                      className={`inline-flex items-center gap-1.5 mono text-[10px] ${
                        d.status === 'INDEXED' && !d.stale
                          ? 'text-[var(--success)]'
                          : d.status === 'ERROR'
                            ? 'text-[var(--error)]'
                            : 'text-[var(--warning)]'
                      }`}
                    >
                      {d.status === 'PROCESSING' ? (
                        <LoaderCircle size={11} className="animate-spin" />
                      ) : (
                        <span>{d.status === 'INDEXED' ? '●' : '○'}</span>
                      )}

                      {d.stale
                        ? 'STALE · RE-INDEX'
                        : d.status === 'PROCESSING' && d.progress
                          ? `PROCESSING · ${d.progress.stage.toUpperCase()}${
                              d.progress.total != null &&
                              d.progress.current != null
                                ? ` ${d.progress.current}/${d.progress.total}`
                                : ''
                            }`
                          : d.status}
                    </span>

                    {d.status === 'ERROR' && d.error && (
                      <div className="mt-1 max-w-xs text-[10px] text-[var(--muted)]">
                        {d.error}
                      </div>
                    )}
                  </td>

                  <td className="py-4 mono text-[10px] text-[var(--muted)]">
                    {formatAdded(d.created_at)}
                  </td>

                  <td className="py-4">
                    <div className="flex justify-end gap-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
                      <button
                        title="Open"
                        aria-label={`Open ${d.name}`}
                        onClick={() => open(d)}
                        className="p-2 text-[var(--muted)] hover:text-[var(--text)]"
                      >
                        <Eye size={14} />
                      </button>

                      <button
                        title="Re-index"
                        aria-label={`Re-index ${d.name}`}
                        disabled={d.status === 'PROCESSING'}
                        onClick={() =>
                          void act(
                            () => reindexDocument(d.id),
                            'Could not re-index the document.',
                          )
                        }
                        className="p-2 text-[var(--muted)] hover:text-[var(--text)] disabled:opacity-40"
                      >
                        <RotateCcw size={14} />
                      </button>

                      <button
                        title="Delete"
                        aria-label={`Delete ${d.name}`}
                        onClick={() => remove(d)}
                        className="p-2 text-[var(--muted)] hover:text-[var(--error)]"
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {loaded && docs.length === 0 && (
            <p className="py-10 text-center text-xs text-[var(--muted)]">
              No documents yet. Add a PDF, DOCX, TXT or Markdown file to build
              your knowledge base.
            </p>
          )}
        </div>
      </div>

      {/* Document modal */}
      {selected && (
        <div
          className="fixed inset-0 z-50 grid place-items-center bg-black/20 p-5"
          onMouseDown={close}
        >
          <div
            className="w-full max-w-2xl border rule bg-[var(--bg)] shadow-xl"
            onMouseDown={(e) => e.stopPropagation()}
          >
            {/* Modal header */}
            <div className="flex items-start justify-between border-b rule p-6">
              <div>
                <div className="editorial-label">Document</div>

                <h2 className="mt-2 text-xl font-semibold">{selected.name}</h2>
              </div>

              <button onClick={close} aria-label="Close">
                <X size={18} />
              </button>
            </div>

            {/* Metadata */}
            <div className="grid grid-cols-2 gap-px bg-[var(--border)] sm:grid-cols-3">
              {[
                ['SIZE', formatBytes(selected.size)],
                ['TYPE', selected.type],
                ['PAGES', selected.pages ? String(selected.pages) : '—'],
                ['CHUNKS', String(selected.chunks)],
                ['EMBEDDING', selected.embedding ?? '—'],
                ['STATUS', selected.status],
              ].map((x) => (
                <div key={x[0]} className="bg-[var(--bg)] p-5">
                  <div className="editorial-label">{x[0]}</div>

                  <div className="mt-2 mono text-xs">{x[1]}</div>
                </div>
              ))}
            </div>

            {/* Context toggle + chunk preview */}
            <div className="p-6">
              <div className="flex items-center justify-between border rule p-4">
                <div>
                  <div className="text-sm font-medium">Use as context</div>

                  <div className="mt-1 text-xs text-[var(--muted)]">
                    Allow this document in local retrieval.
                  </div>
                </div>

                <button
                  role="switch"
                  aria-checked={selected.enabled}
                  aria-label="Use as context"
                  onClick={() =>
                    void act(
                      () => setDocumentEnabled(selected.id, !selected.enabled),
                      'Could not update the document.',
                    )
                  }
                  className={`h-5 w-9 p-1 ${
                    selected.enabled
                      ? 'bg-[var(--accent)]'
                      : 'bg-[var(--border)]'
                  }`}
                >
                  <div
                    className={`h-3 w-3 bg-[var(--bg)] ${
                      selected.enabled ? 'ml-auto' : ''
                    }`}
                  />
                </button>
              </div>

              <div className="mt-5 max-h-[260px] overflow-y-auto border rule bg-[var(--surface)] p-4 text-xs">
                {selected.status === 'ERROR' ? (
                  <p className="text-[var(--error)]">{selected.error}</p>
                ) : selected.status === 'PROCESSING' ? (
                  <p className="text-[var(--muted)]">
                    Indexing
                    {selected.progress
                      ? ` · ${selected.progress.stage}`
                      : '…'}
                  </p>
                ) : detail && detail.id === selected.id ? (
                  <ol className="space-y-4">
                    {detail.chunk_preview.map((chunk) => (
                      <li key={chunk.index}>
                        <div className="mono text-[10px] text-[var(--muted)]">
                          CHUNK {chunk.index + 1}
                          {chunk.page ? ` · PAGE ${chunk.page}` : ''}
                        </div>

                        <p className="mt-1 whitespace-pre-wrap leading-5">
                          {chunk.text}
                        </p>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p className="text-[var(--muted)]">Loading preview…</p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
