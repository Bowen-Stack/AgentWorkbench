import { animate } from 'framer-motion'
import { useEffect, useState, type ReactNode } from 'react'

const EXPO = [0.16, 1, 0.3, 1] as const

/** 纯 CSS 入场：动画结束恒为可见，不依赖观察器，避免内容卡在隐藏态。 */
export function Reveal({
  children,
  delay = 0,
  className,
}: {
  children: ReactNode
  delay?: number
  className?: string
}) {
  return (
    <div
      data-rv
      className={className}
      style={delay > 0 ? { animationDelay: `${delay}s` } : undefined}
    >
      {children}
    </div>
  )
}

export function CountUp({
  value,
  className,
  suffix = '',
  duration = 0.9,
  decimals = 0,
}: {
  value: number
  className?: string
  suffix?: string
  duration?: number
  decimals?: number
}) {
  const [display, setDisplay] = useState(0)

  useEffect(() => {
    const controls = animate(0, value, {
      duration,
      ease: EXPO,
      onUpdate: (latest) => setDisplay(latest),
    })
    return () => controls.stop()
  }, [value, duration])

  const formatted = display.toLocaleString(undefined, {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })

  return (
    <span className={className}>
      {formatted}
      {suffix && <em className="not-italic text-ink-soft">{suffix}</em>}
    </span>
  )
}
