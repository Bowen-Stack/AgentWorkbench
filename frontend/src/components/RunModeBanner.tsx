import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { browserModeLabel, extractRuntimeModes, sandboxModeLabel } from '../lib/runtimeMode'

/**
 * AW-11: persistent banner shown while the backend is running the scripted
 * MockProvider. Renders nothing when the stats endpoint does not report a mock
 * mode (older backend) or when a real model is configured.
 */
export function RunModeBanner({ className = '' }: { className?: string }) {
  const stats = useQuery({
    queryKey: ['stats'],
    queryFn: api.getStats,
    refetchInterval: 10_000,
    retry: false,
  })
  const modes = extractRuntimeModes(stats.data)
  if (modes.mockLlm !== true) return null

  const extras = [
    modes.browserMode ? `浏览器：${browserModeLabel(modes.browserMode)}` : null,
    modes.sandboxMode ? `沙箱：${sandboxModeLabel(modes.sandboxMode)}` : null,
  ].filter(Boolean)

  return (
    <div
      role="status"
      data-testid="mock-mode-banner"
      className={`border-b border-warning/50 bg-warning/15 px-4 py-2 text-center text-[13px] font-semibold text-warning-text ${className}`}
    >
      <span aria-hidden="true">⚠ </span>
      模拟模式：当前结果由脚本生成的演示数据，不是真实模型的输出。
      {extras.length > 0 && (
        <span className="ml-2 font-normal text-ink-soft">（{extras.join(' · ')}）</span>
      )}
    </div>
  )
}

/**
 * Compact runtime mode readout for surfaces that are not the banner. Hidden
 * when the backend does not report any runtime fields yet.
 */
export function RuntimeModeReadout({ modes }: { modes: ReturnType<typeof extractRuntimeModes> }) {
  const parts: string[] = []
  if (modes.mockLlm !== null) parts.push(modes.mockLlm ? '模拟模型' : '真实模型')
  if (modes.browserMode) parts.push(`浏览器 ${browserModeLabel(modes.browserMode)}`)
  if (modes.sandboxMode) parts.push(`沙箱 ${sandboxModeLabel(modes.sandboxMode)}`)
  if (parts.length === 0) return null
  return (
    <p className="text-[11px] leading-5 text-muted" data-testid="runtime-mode-readout">
      当前运行模式：{parts.join(' · ')}
    </p>
  )
}

export default RunModeBanner
