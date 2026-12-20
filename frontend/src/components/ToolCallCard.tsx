import type { ToolCall } from '../lib/types'

interface ToolCallCardProps {
  call: ToolCall
}

const APPROVAL_LABEL: Record<string, string> = {
  pending: '待审批',
  approved: '已批准',
  rejected: '已拒绝',
  timeout: '超时拒绝',
}

export function ToolCallCard({ call }: ToolCallCardProps) {
  const failed = Boolean(call.error)
  return (
    <div className="hud-panel relative min-w-0" title="tool.called" data-event-type="tool.called">
      <div className="flex items-center gap-3 border-b border-hud px-3 py-2">
        <span className="micro">调用工具</span>
        <span className="font-mono text-[11px] text-accent-text">{call.name}</span>
        {call.risk_level === 'high' && <span className="micro text-warning-text">⚠ 高风险</span>}
        {call.approval && <span className="micro">{APPROVAL_LABEL[call.approval]}</span>}
        {call.duration_ms != null && (
          <span className="ml-auto font-mono text-[11px] text-muted">{call.duration_ms}ms</span>
        )}
      </div>
      <details>
        <summary className="micro cursor-pointer select-none px-3 py-1.5 transition-colors hover:text-ink/70">
          参数 / 结果
        </summary>
        <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all border-t border-hud bg-surface/60 px-3 py-2 font-mono text-[11px] leading-5 text-ink/60">
          {JSON.stringify(call.arguments, null, 2)}
        </pre>
        {(call.result || call.error) && (
          <pre
            className={`max-h-40 overflow-auto whitespace-pre-wrap break-all border-t border-hud bg-surface/60 px-3 py-2 font-mono text-[11px] leading-5 ${
              failed ? 'text-danger' : 'text-ink/60'
            }`}
          >
            {call.error ?? call.result}
          </pre>
        )}
      </details>
    </div>
  )
}

export default ToolCallCard
