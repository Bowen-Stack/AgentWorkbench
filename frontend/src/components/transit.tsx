import type { TaskStatus } from '../lib/types'

/**
 * Drawed status marks — one consistent 1.6px stroke, currentColor, 14px grid.
 * Replaces Unicode glyphs so the icon system is authored, not emoji-prone.
 */
export function StatusIcon({ status, size = 14 }: { status: TaskStatus; size?: number }) {
  const common = {
    width: size,
    height: size,
    viewBox: '0 0 16 16',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.6,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    'aria-hidden': true,
  }
  switch (status) {
    case 'running':
      return (
        <svg {...common}>
          <path d="M5 3.5 L11 8 L5 12.5 Z" />
        </svg>
      )
    case 'completed':
      return (
        <svg {...common}>
          <path d="M3 8.5 L6.5 12 L13 4.5" />
        </svg>
      )
    case 'failed':
      return (
        <svg {...common}>
          <path d="M4 4 L12 12 M12 4 L4 12" />
        </svg>
      )
    case 'cancelled':
      return (
        <svg {...common}>
          <circle cx="8" cy="8" r="5.5" />
          <path d="M4.5 11.5 L11.5 4.5" />
        </svg>
      )
    case 'interrupted':
      return (
        <svg {...common}>
          <path d="M6 4 V12 M10 4 V12" />
        </svg>
      )
    default:
      return (
        <svg {...common}>
          <circle cx="8" cy="8" r="5.5" />
        </svg>
      )
  }
}

/**
 * Platform-edge latency ticks — recent tool latencies drawn as a row of station
 * platform marks (height encodes ms), the transit-native replacement for a
 * generic sparkline.
 */
export function LatencyTicks({ values, color = '#5B93FF' }: { values: number[]; color?: string }) {
  if (values.length < 2) {
    return <div className="h-8 w-full rounded-sm bg-ink/5" />
  }
  const max = Math.max(...values, 1)
  return (
    <div className="flex h-8 items-end gap-1" aria-hidden="true">
      {values.slice(-24).map((v, i) => (
        <span
          key={i}
          className="flex-1 rounded-t-sm"
          style={{
            height: `${18 + (v / max) * 82}%`,
            background: color,
            opacity: 0.55 + (v / max) * 0.45,
          }}
        />
      ))}
    </div>
  )
}

/**
 * Track-occupancy bar — the transit-native readout replacing a progress ring.
 * A horizontal rail with station ticks; the filled segment is the occupied portion.
 */
export function TrackBar({
  value,
  max,
  label,
  color = '#5B93FF',
}: {
  value: number
  max: number
  label: string
  color?: string
}) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <span className="micro">{label}</span>
        <span className="font-mono text-sm text-ink">{Math.round(pct)}%</span>
      </div>
      <div className="relative mt-2 h-2 rounded-full bg-ink/10">
        <div
          className="absolute inset-y-0 left-0 rounded-full"
          style={{
            width: `${pct}%`,
            background: color,
            transition: 'width .6s cubic-bezier(.16,1,.3,1)',
          }}
        />
        {[25, 50, 75].map((t) => (
          <span
            key={t}
            className="absolute top-1/2 h-3 w-px -translate-y-1/2 bg-paper/70"
            style={{ left: `${t}%` }}
          />
        ))}
      </div>
    </div>
  )
}
