import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import {
  browserModeLabel,
  extractRuntimeModes,
  sandboxModeLabel,
  type ResolvedRuntimeModes,
} from '../lib/runtimeMode'

function runtimeWarnings(stats: ResolvedRuntimeModes, raw: unknown): string[] {
  const degradations = (raw as { degradations?: { message?: unknown }[] } | undefined)?.degradations
  if (Array.isArray(degradations)) {
    const messages = degradations
      .map((item) => (typeof item?.message === 'string' ? item.message : ''))
      .filter((message) => message.length > 0)
    if (messages.length > 0) return messages
  }
  const warnings: string[] = []
  if (stats.mockLlm === true) {
    warnings.push('模拟模式：当前结果由脚本生成的演示数据，不是真实模型的输出。')
  }
  const rawStats = raw as
    | {
        llm_mode?: string | null
        runtime_health?: Record<string, string> | null
      }
    | undefined
  if (rawStats?.llm_mode === 'replay') {
    warnings.push('模型调用降级：当前处于录制回放模式，不调用真实模型。')
  }
  if (stats.sandboxMode?.toLowerCase() === 'local') {
    warnings.push('沙箱降级：本地模式运行，没有网络与文件系统隔离。')
  }
  if (stats.browserMode?.toLowerCase() === 'fake') {
    warnings.push('浏览器降级：使用内置假浏览器（fixture），不抓取真实网页。')
  }
  const health = rawStats?.runtime_health ?? {}
  if (health.browser) warnings.push(`真实浏览器不可用：${health.browser}`)
  if (health.sandbox) warnings.push(`沙箱不可用：${health.sandbox}`)
  return warnings
}

/**
 * AW-11 + 第二轮运行模式：后端报告模拟模型、录制回放、假浏览器、本地沙箱降级，
 * 或运行时发现真实浏览器/沙箱不可用时，持续提示用户当前结果的可信边界。
 */
export function RunModeBanner({ className = '' }: { className?: string }) {
  const stats = useQuery({
    queryKey: ['stats'],
    queryFn: api.getStats,
    refetchInterval: 10_000,
    retry: false,
  })
  const modes = extractRuntimeModes(stats.data)
  const warnings = runtimeWarnings(modes, stats.data)
  if (warnings.length === 0) return null
  const isMock = modes.mockLlm === true || warnings.some((message) => message.includes('模拟模式'))

  return (
    <div
      role="status"
      data-testid={isMock ? 'mock-mode-banner' : 'runtime-warning-banner'}
      className={`border-b border-warning/50 bg-warning/15 px-4 py-2 text-center text-[13px] font-semibold text-warning-text ${className}`}
    >
      <span aria-hidden="true">⚠ </span>
      {warnings.map((message, index) => (
        <span key={message}>
          {index > 0 && <span className="mx-1 text-ink-soft">·</span>}
          {message}
        </span>
      ))}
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
