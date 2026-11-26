import { useRef, type MouseEvent, type ReactNode } from 'react'
import { prefersReducedMotion } from '../lib/pointer'

/** 卡片 3D 倾斜 + 跟随鼠标的径向高光。 */
export function TiltCard({
  children,
  className = '',
  rx = 9,
  ry = 11,
}: {
  children: ReactNode
  className?: string
  rx?: number
  ry?: number
}) {
  const ref = useRef<HTMLDivElement>(null)

  const onMove = (event: MouseEvent<HTMLDivElement>) => {
    if (prefersReducedMotion()) return
    const el = ref.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const px = (event.clientX - rect.left) / rect.width - 0.5
    const py = (event.clientY - rect.top) / rect.height - 0.5
    el.style.setProperty('--mx', `${(px + 0.5) * 100}%`)
    el.style.setProperty('--my', `${(py + 0.5) * 100}%`)
    el.style.transform = `perspective(760px) rotateX(${-py * rx}deg) rotateY(${px * ry}deg) translateY(-6px)`
  }

  const onLeave = () => {
    const el = ref.current
    if (el) el.style.transform = ''
  }

  return (
    <div ref={ref} className={`tilt-card ${className}`} onMouseMove={onMove} onMouseLeave={onLeave}>
      {children}
    </div>
  )
}

/** 磁性按钮容器：按钮/链接跟随鼠标轻微位移。 */
export function Magnetic({
  children,
  className = '',
  strength = 0.2,
}: {
  children: ReactNode
  className?: string
  strength?: number
}) {
  const ref = useRef<HTMLSpanElement>(null)

  const onMove = (event: MouseEvent<HTMLSpanElement>) => {
    if (prefersReducedMotion()) return
    const el = ref.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    el.style.transform = `translate(${(event.clientX - rect.left - rect.width / 2) * strength}px, ${
      (event.clientY - rect.top - rect.height / 2) * strength * 1.4
    }px)`
  }

  const onLeave = () => {
    const el = ref.current
    if (el) el.style.transform = 'translate(0,0)'
  }

  return (
    <span ref={ref} className={`magnetic ${className}`} onMouseMove={onMove} onMouseLeave={onLeave}>
      {children}
    </span>
  )
}
