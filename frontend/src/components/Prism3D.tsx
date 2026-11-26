import { useEffect, useRef } from 'react'
import { initPointer, pointer, prefersReducedMotion } from '../lib/pointer'

/** 方案二的 3D 玻璃棱镜主视觉：鼠标 + 滚动驱动倾斜，带缓动跟随。 */
export function Prism3D() {
  const tiltRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    initPointer()
    if (prefersReducedMotion()) return

    let frame = 0
    let rx = 0
    let ry = 0
    const loop = () => {
      const targetX = -pointer.y * 13 + Math.min(pointer.scrollY * 0.012, 16)
      const targetY = pointer.x * 20
      rx += (targetX - rx) * 0.07
      ry += (targetY - ry) * 0.07
      if (tiltRef.current) {
        tiltRef.current.style.transform = `rotateX(${rx}deg) rotateY(${ry}deg)`
      }
      frame = requestAnimationFrame(loop)
    }
    frame = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(frame)
  }, [])

  return (
    <div className="prism-stage" aria-hidden="true">
      <div className="halo" />
      <div className="ringline" />
      <div className="ringline r2" />
      <div className="prism-shadow" />
      <div ref={tiltRef} className="prism-tilt">
        <div className="prism">
          <div className="face" />
          <div className="face" />
          <div className="face" />
          <div className="face" />
          <div className="face" />
          <div className="face" />
          <div className="core" />
        </div>
      </div>
      <div className="float-tag ft1" style={{ top: 66, left: 6, animationDelay: '0s' }}>
        01 / ORCHESTRATION
      </div>
      <div className="float-tag ft2" style={{ bottom: 86, right: 0, animationDelay: '-2.2s' }}>
        trace.jsonl ↗
      </div>
      <div className="float-tag ft3" style={{ top: '46%', right: -6, animationDelay: '-3.6s' }}>
        REAL TELEMETRY
      </div>
    </div>
  )
}

export default Prism3D
