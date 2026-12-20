import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import { extractRuntimeModes } from '../lib/runtimeMode'
import type { Stats } from '../lib/types'
import { RunModeBanner, RuntimeModeReadout } from './RunModeBanner'

const BASE: Stats = {
  tasks: 0,
  completed: 0,
  running: 0,
  failed: 0,
  tokens: 0,
  steps: 0,
  events: 0,
  tool_calls: 0,
  injections: 0,
  egress_blocked: 0,
  approvals: 0,
  per_agent: {},
  latencies: [],
  recent: [],
  uptime_s: 0,
  budget_tokens: 200_000,
  max_steps: 20,
  concurrency: 2,
  llm: { calls: 0, tokens: 0, avg_ms: 0, max_ms: 0, recent: [] },
  cost_per_1k_tokens: 0,
  cost_estimate: 0,
}

function renderBanner(stats: Stats) {
  vi.spyOn(api, 'getStats').mockResolvedValue(stats)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <RunModeBanner />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('extractRuntimeModes', () => {
  it('stays silent when the backend does not report runtime fields', () => {
    expect(extractRuntimeModes(BASE)).toEqual({
      mockLlm: null,
      browserMode: null,
      sandboxMode: null,
      provider: null,
    })
  })

  it('reads top-level mock_llm / browser_mode / sandbox_mode', () => {
    const modes = extractRuntimeModes({
      ...BASE,
      mock_llm: true,
      browser_mode: 'fake',
      sandbox_mode: 'docker',
    })
    expect(modes).toMatchObject({ mockLlm: true, browserMode: 'fake', sandboxMode: 'docker' })
  })

  it('reads a nested runtime object and provider aliases', () => {
    const modes = extractRuntimeModes({
      ...BASE,
      runtime: {
        llm_provider: 'mock',
        browser_mode: 'playwright',
        sandbox_mode: 'local',
      },
    })
    expect(modes).toMatchObject({
      mockLlm: true,
      browserMode: 'playwright',
      sandboxMode: 'local',
    })
  })

  it('does not treat a real provider as mock', () => {
    const modes = extractRuntimeModes({
      ...BASE,
      runtime: { mock_llm: false, llm_provider: 'openai', browser_mode: 'playwright' },
    })
    expect(modes.mockLlm).toBe(false)
  })
})

describe('RunModeBanner (AW-11)', () => {
  it('shows the demo-data warning when the mock model is active', async () => {
    renderBanner({ ...BASE, mock_llm: true, browser_mode: 'fake', sandbox_mode: 'local' })
    const banner = await screen.findByTestId('mock-mode-banner')
    expect(banner).toHaveTextContent('模拟模式')
    expect(banner).toHaveTextContent('脚本生成的演示数据')
    expect(banner).toHaveTextContent('不是真实模型的输出')
    expect(banner).toHaveTextContent('假浏览器')
  })

  it('renders nothing when the backend omits runtime fields', async () => {
    renderBanner(BASE)
    await waitFor(() => expect(api.getStats).toHaveBeenCalled())
    expect(screen.queryByTestId('mock-mode-banner')).not.toBeInTheDocument()
  })

  it('renders nothing when a real model is active', async () => {
    renderBanner({ ...BASE, mock_llm: false, browser_mode: 'playwright' })
    await waitFor(() => expect(api.getStats).toHaveBeenCalled())
    expect(screen.queryByTestId('mock-mode-banner')).not.toBeInTheDocument()
  })

  it('warns when real browser or sandbox is degraded even with a real model', async () => {
    renderBanner({
      ...BASE,
      mock_llm: false,
      browser_mode: 'playwright',
      sandbox_mode: 'local',
      runtime_health: { browser: 'executable missing', sandbox: 'image not available' },
    })
    const banner = await screen.findByTestId('runtime-warning-banner')
    expect(banner).toHaveTextContent('沙箱降级')
    expect(banner).toHaveTextContent('真实浏览器不可用')
    expect(banner).toHaveTextContent('沙箱不可用')
  })

  it('renders backend-reported degradations such as replay mode', async () => {
    renderBanner({
      ...BASE,
      mock_llm: false,
      browser_mode: 'playwright',
      sandbox_mode: 'docker',
      degradations: [
        { code: 'replay_llm', message: '模型调用降级：当前处于录制回放模式，不调用真实模型。' },
      ],
    })
    const banner = await screen.findByTestId('runtime-warning-banner')
    expect(banner).toHaveTextContent('录制回放模式')
  })
})

describe('RuntimeModeReadout', () => {
  it('hides when everything is unknown and renders reported modes otherwise', () => {
    const { container, rerender } = render(<RuntimeModeReadout modes={extractRuntimeModes(BASE)} />)
    expect(container).toBeEmptyDOMElement()
    rerender(
      <RuntimeModeReadout
        modes={extractRuntimeModes({
          ...BASE,
          mock_llm: false,
          browser_mode: 'playwright',
          sandbox_mode: 'docker',
        })}
      />,
    )
    expect(screen.getByTestId('runtime-mode-readout')).toHaveTextContent('真实模型')
    expect(screen.getByTestId('runtime-mode-readout')).toHaveTextContent('真实浏览器')
    expect(screen.getByTestId('runtime-mode-readout')).toHaveTextContent('Docker')
  })
})
