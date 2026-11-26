/** 全局指针/滚动状态：供 3D 棱镜、光球视差与卡片倾斜共享。 */
export const pointer = {
  x: 0,
  y: 0,
  scrollY: 0,
  active: false,
}

let initialized = false

export function initPointer(): void {
  if (initialized || typeof window === 'undefined') return
  initialized = true
  window.addEventListener(
    'mousemove',
    (event) => {
      pointer.x = (event.clientX / window.innerWidth - 0.5) * 2
      pointer.y = (event.clientY / window.innerHeight - 0.5) * 2
      pointer.active = true
    },
    { passive: true },
  )
  window.addEventListener(
    'scroll',
    () => {
      pointer.scrollY = window.scrollY
    },
    { passive: true },
  )
}

export function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}
