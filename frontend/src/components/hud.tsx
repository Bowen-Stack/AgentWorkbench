import type { ReactNode } from 'react'

export function Corners({ className = 'border-teal/50' }: { className?: string }) {
  return (
    <>
      <span
        className={`pointer-events-none absolute left-0 top-0 h-2.5 w-2.5 border-l border-t ${className}`}
      />
      <span
        className={`pointer-events-none absolute right-0 top-0 h-2.5 w-2.5 border-r border-t ${className}`}
      />
      <span
        className={`pointer-events-none absolute bottom-0 left-0 h-2.5 w-2.5 border-b border-l ${className}`}
      />
      <span
        className={`pointer-events-none absolute bottom-0 right-0 h-2.5 w-2.5 border-b border-r ${className}`}
      />
    </>
  )
}

export function HudPanel({
  index,
  title,
  right,
  children,
  className = '',
  scan = false,
}: {
  index?: string
  title: string
  right?: ReactNode
  children: ReactNode
  className?: string
  scan?: boolean
}) {
  return (
    <section className={`hud-panel ${scan ? 'hud-scan' : ''} ${className}`}>
      <Corners />
      <header className="flex items-center gap-3 border-b border-hud px-4 py-2.5">
        {index && <span className="font-mono text-[10px] text-teal">{index}</span>}
        <h3 className="font-tech text-[11px] font-semibold uppercase tracking-micro text-frost/80">
          {title}
        </h3>
        <div className="ml-auto flex items-center gap-2">{right}</div>
      </header>
      <div className="relative p-4">{children}</div>
    </section>
  )
}

export function Led({ color, on = true }: { color: string; on?: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-block h-1.5 w-1.5 rounded-full ${on ? 'animate-pulse' : ''}`}
      style={{
        backgroundColor: color,
        boxShadow: on ? `0 0 8px ${color}` : 'none',
        opacity: on ? 1 : 0.3,
      }}
    />
  )
}

export function Radar({ blips }: { blips: { color: string; x: number; y: number }[] }) {
  return (
    <div className="relative mx-auto aspect-square w-full max-w-[190px]">
      <div className="absolute inset-0 rounded-full border border-hud" />
      <div className="absolute inset-[18%] rounded-full border border-hud" />
      <div className="absolute inset-[38%] rounded-full border border-hud" />
      <div className="absolute left-1/2 top-0 h-full w-px bg-ink/10" />
      <div className="absolute left-0 top-1/2 h-px w-full bg-ink/10" />
      <div
        className="absolute inset-0 animate-spin-slow rounded-full"
        style={{
          background: 'conic-gradient(from 0deg, rgba(79,70,229,0.18), transparent 70deg)',
        }}
      />
      <span className="absolute left-1/2 top-1/2 h-1.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-electric shadow-[0_0_10px_#4f46e5]" />
      {blips.map((blip, index) => (
        <span
          key={index}
          className="absolute h-1 w-1 rounded-full"
          style={{
            left: `${blip.x}%`,
            top: `${blip.y}%`,
            backgroundColor: blip.color,
            boxShadow: `0 0 6px ${blip.color}`,
          }}
        />
      ))}
    </div>
  )
}

export function Gauge({ value, max, label }: { value: number; max: number; label: string }) {
  const pct = max > 0 ? Math.min(1, value / max) : 0
  const circumference = 2 * Math.PI * 34
  return (
    <div className="flex items-center gap-4">
      <svg viewBox="0 0 80 80" className="h-20 w-20 -rotate-90">
        <circle cx="40" cy="40" r="34" fill="none" stroke="rgba(79,70,229,0.12)" strokeWidth="4" />
        <circle
          cx="40"
          cy="40"
          r="34"
          fill="none"
          stroke="#4f46e5"
          strokeWidth="4"
          strokeLinecap="round"
          strokeDasharray={`${pct * circumference} ${circumference}`}
          style={{ filter: 'drop-shadow(0 0 6px rgba(79,70,229,0.4))' }}
        />
      </svg>
      <div>
        <p className="font-mono text-lg text-frost">{Math.round(pct * 100)}%</p>
        <p className="micro mt-1">{label}</p>
      </div>
    </div>
  )
}

export function Sparkline({ values, color = '#0ea5e9' }: { values: number[]; color?: string }) {
  if (values.length < 2) {
    return <div className="h-6 w-full rounded-sm bg-electric/5" />
  }
  const max = Math.max(...values, 1)
  const points = values
    .map((v, i) => `${(i / (values.length - 1)) * 100},${24 - (v / max) * 20}`)
    .join(' ')
  return (
    <svg viewBox="0 0 100 24" preserveAspectRatio="none" className="h-6 w-full">
      <polyline
        points={points}
        fill="none"
        stroke={color}
        strokeWidth="1.2"
        style={{ filter: `drop-shadow(0 0 4px ${color})` }}
      />
    </svg>
  )
}
