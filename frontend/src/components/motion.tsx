import { animate, useReducedMotion } from 'framer-motion'
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'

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
  style,
}: {
  value: number
  className?: string
  suffix?: string
  duration?: number
  decimals?: number
  style?: CSSProperties
}) {
  const [display, setDisplay] = useState(value)
  // AW3-17: honor the OS reduced-motion setting instead of animating numbers.
  const reduceMotion = useReducedMotion()
  // Transition from the last shown value, not from 0: live telemetry refetches
  // every 2s and a reset-to-zero sweep makes running numbers unreadable.
  const fromRef = useRef(value)

  useEffect(() => {
    if (reduceMotion) {
      fromRef.current = value
      return
    }
    const controls = animate(fromRef.current, value, {
      duration,
      ease: EXPO,
      onUpdate: (latest) => {
        fromRef.current = latest
        setDisplay(latest)
      },
    })
    return () => controls.stop()
  }, [value, duration, reduceMotion])

  const shown = reduceMotion ? value : display
  const formatted = shown.toLocaleString(undefined, {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })

  return (
    <span className={className} style={style}>
      {formatted}
      {suffix && <em className="not-italic text-ink-soft">{suffix}</em>}
    </span>
  )
}
