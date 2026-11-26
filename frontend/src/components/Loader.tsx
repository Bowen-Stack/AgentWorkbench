import { useEffect, useState } from 'react'

const LINES = [
  'link message bus',
  'register tool whitelist',
  'open checkpoint wal',
  'ignite particle core',
]

export function Loader() {
  const [step, setStep] = useState(0)
  const [gone, setGone] = useState(false)
  const [hidden, setHidden] = useState(false)

  useEffect(() => {
    const timers: number[] = []
    LINES.forEach((_, index) => {
      timers.push(window.setTimeout(() => setStep(index + 1), 240 * (index + 1)))
    })
    timers.push(window.setTimeout(() => setGone(true), 240 * LINES.length + 320))
    timers.push(window.setTimeout(() => setHidden(true), 240 * LINES.length + 900))
    return () => timers.forEach((t) => window.clearTimeout(t))
  }, [])

  if (hidden) return null
  return (
    <div
      className={`fixed inset-0 z-50 flex flex-col items-center justify-center bg-paper transition-opacity duration-500 ${
        gone ? 'pointer-events-none opacity-0' : 'opacity-100'
      }`}
    >
      <svg viewBox="0 0 48 48" className="h-12 w-12">
        <polygon
          points="24,3 42,13.5 42,34.5 24,45 6,34.5 6,13.5"
          fill="none"
          stroke="#4f46e5"
          strokeWidth="1.5"
        />
        <circle cx="24" cy="24" r="5" fill="#0ea5e9" />
        <circle
          cx="24"
          cy="24"
          r="9"
          fill="none"
          stroke="#4f46e5"
          strokeWidth="0.75"
          opacity="0.5"
        />
      </svg>
      <p className="mt-5 font-pixel text-2xl text-cyanink">{Math.min(100, step * 25)}%</p>
      <div className="mt-4 h-24 space-y-1 font-mono text-[10px] text-slate">
        {LINES.slice(0, step).map((line) => (
          <p key={line}>
            {line} … <span className="text-teal">ok</span>
          </p>
        ))}
      </div>
    </div>
  )
}

export default Loader
