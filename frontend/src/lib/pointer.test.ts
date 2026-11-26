import { afterEach, describe, expect, it, vi } from 'vitest'
import { initPointer, pointer, prefersReducedMotion } from './pointer'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('initPointer', () => {
  it('normalizes mousemove coordinates into [-1, 1] and marks the pointer active', () => {
    initPointer()
    window.innerWidth = 1000
    window.innerHeight = 500
    window.dispatchEvent(new MouseEvent('mousemove', { clientX: 750, clientY: 125 }))
    expect(pointer.x).toBeCloseTo(0.5)
    expect(pointer.y).toBeCloseTo(-0.5)
    expect(pointer.active).toBe(true)
  })

  it('mirrors window.scrollY on scroll events', () => {
    initPointer()
    Object.defineProperty(window, 'scrollY', { value: 240, configurable: true })
    window.dispatchEvent(new Event('scroll'))
    expect(pointer.scrollY).toBe(240)
  })
})

describe('prefersReducedMotion', () => {
  it('reflects the media query match', () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: true })),
    )
    expect(prefersReducedMotion()).toBe(true)
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: false })),
    )
    expect(prefersReducedMotion()).toBe(false)
  })
})
