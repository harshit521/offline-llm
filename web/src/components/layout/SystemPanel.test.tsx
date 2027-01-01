import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getSystemStatus } from '@/lib/api'
import { STATUS } from '@/test/systemStatus'
import { SystemPanel } from './SystemPanel'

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

describe('SystemPanel', () => {
  it('shows live backend state instead of placeholder metrics', async () => {
    render(<SystemPanel />)

    expect(await screen.findByText('qwen-test.gguf')).toBeInTheDocument()
    expect(screen.getByText(/embed-test/)).toBeInTheDocument()
    expect(screen.getByText('18')).toBeInTheDocument()
    expect(screen.getByText('42')).toBeInTheDocument()
    expect(screen.getByText('850 ms')).toBeInTheDocument()
    expect(screen.getByText('17')).toBeInTheDocument()
    expect(screen.getByText('10')).toBeInTheDocument()
    expect(screen.getByText('256 MB')).toBeInTheDocument()

    expect(screen.queryByText('24 tok/s')).not.toBeInTheDocument()
    expect(screen.queryByText('1.2s')).not.toBeInTheDocument()
    expect(screen.queryByText('8.4 GB')).not.toBeInTheDocument()
    expect(screen.queryByText('32%')).not.toBeInTheDocument()
    expect(screen.queryByText('ACTIVE')).not.toBeInTheDocument()
  })
})
