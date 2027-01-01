import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getSystemStatus } from '@/lib/api'
import { STATUS } from '@/test/systemStatus'
import System from './System'

vi.mock('@/lib/api', () => ({
  getSystemStatus: vi.fn(),
}))

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(getSystemStatus).mockResolvedValue(STATUS)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('System page', () => {
  it('renders real runtime, embedding, vector, storage and telemetry values', async () => {
    render(<System />)

    expect(await screen.findAllByText('qwen-test.gguf')).not.toHaveLength(0)
    expect(screen.getByText('embed-test')).toBeInTheDocument()
    expect(screen.getByText(/READY · 42 VECTORS/)).toBeInTheDocument()
    expect(screen.getByText(/PID 999 · 10 CPU CORES/)).toBeInTheDocument()
    expect(screen.getByText('2m 5s')).toBeInTheDocument()
    expect(screen.getByText('17')).toBeInTheDocument()
    expect(screen.getByText('850 ms')).toBeInTheDocument()
    expect(screen.getByText('IDLE')).toBeInTheDocument()
    expect(screen.getByText('256 MB')).toBeInTheDocument()
    expect(
      screen.getByText(/18 chunks · 1 stale · 0 processing · 1 errors/),
    ).toBeInTheDocument()
    expect(screen.getByText(/TOP K/)).toBeInTheDocument()
  })

  it('does not show the old hardcoded placeholder values', async () => {
    render(<System />)
    await screen.findAllByText('qwen-test.gguf')

    expect(screen.queryByText(/CHROMADB/)).not.toBeInTheDocument()
    expect(screen.queryByText(/8\.4 GB/)).not.toBeInTheDocument()
    expect(screen.queryByText(/18\.4 GB/)).not.toBeInTheDocument()
    expect(screen.queryByText('24')).not.toBeInTheDocument()
    expect(screen.queryByText('32%')).not.toBeInTheDocument()
  })

  it('shows embedding configuration problems returned by the backend', async () => {
    vi.mocked(getSystemStatus).mockResolvedValue({
      ...STATUS,
      embedding: {
        ...STATUS.embedding,
        configured: false,
        configured_model: null,
        status: 'unloaded',
        warnings: ['CHUNK_SIZE is too large.'],
      },
      vector_store: {
        ...STATUS.vector_store,
        backend: 'chroma',
        ready: false,
        vectors: null,
        reason: 'chromadb is not installed.',
      },
    })
    render(<System />)

    expect(await screen.findByText(/No embedding model is configured/)).toBeInTheDocument()
    expect(screen.getByText(/CHUNK_SIZE is too large/)).toBeInTheDocument()
    expect(screen.getByText(/Vector backend unavailable: chromadb/)).toBeInTheDocument()
  })

  it('reports when the backend status cannot be reached', async () => {
    vi.mocked(getSystemStatus).mockRejectedValue(new Error('Network down'))
    render(<System />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Network down')
  })
})
