import type { ReactNode } from 'react'

/**
 * Retained for compatibility; the transit world does not use HUD corner
 * brackets, so this renders nothing.
 */
export function Corners(_props: { className?: string }) {
  return null
}

export function HudPanel({
  title,
  right,
  children,
  className = '',
}: {
  index?: string
  title: string
  right?: ReactNode
  children: ReactNode
  className?: string
  scan?: boolean
}) {
  return (
    <section className={`hud-panel ${className}`}>
      <header className="flex items-center gap-3 border-b border-hud px-4 py-2.5">
        <h3 className="display text-[12px] font-bold uppercase tracking-micro text-ink-soft">
          {title}
        </h3>
        <div className="ml-auto flex items-center gap-2">{right}</div>
      </header>
      <div className="p-4">{children}</div>
    </section>
  )
}

export function Led({ color, on = true }: { color: string; on?: boolean }) {
  return (
    <span
      aria-hidden="true"
      className="inline-block h-2 w-2 rounded-full"
      style={{ backgroundColor: color, opacity: on ? 1 : 0.35 }}
    />
  )
}

export function Gauge({ value, max, label }: { value: number; max: number; label: string }) {
  const pct = max > 0 ? Math.min(1, value / max) : 0
  const circumference = 2 * Math.PI * 34
  return (
    <div className="flex items-center gap-4">
      <svg viewBox="0 0 80 80" className="h-20 w-20 -rotate-90">
        <circle
          cx="40"
          cy="40"
          r="34"
          fill="none"
          stroke="rgba(244,246,250,0.12)"
          strokeWidth="5"
        />
        <circle
          cx="40"
          cy="40"
          r="34"
          fill="none"
          stroke="#5B93FF"
          strokeWidth="5"
          strokeLinecap="round"
          strokeDasharray={`${pct * circumference} ${circumference}`}
          style={{ transition: 'stroke-dasharray .6s cubic-bezier(.16,1,.3,1)' }}
        />
      </svg>
      <div>
        <p className="font-mono text-lg text-ink">{Math.round(pct * 100)}%</p>
        <p className="micro mt-1">{label}</p>
      </div>
    </div>
  )
}

export function Sparkline({ values, color = '#5B93FF' }: { values: number[]; color?: string }) {
  if (values.length < 2) {
    return <div className="h-6 w-full rounded-sm bg-ink/5" />
  }
  const max = Math.max(...values, 1)
  const points = values
    .map((v, i) => `${(i / (values.length - 1)) * 100},${24 - (v / max) * 20}`)
    .join(' ')
  return (
    <svg viewBox="0 0 100 24" preserveAspectRatio="none" className="h-6 w-full">
      <polyline points={points} fill="none" stroke={color} strokeWidth="1.5" />
    </svg>
  )
}
