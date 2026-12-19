import type { Stats } from './types'

export interface ResolvedRuntimeModes {
  /** true = scripted mock model, false = real model, null = backend did not report it. */
  mockLlm: boolean | null
  /** Browser implementation reported by the backend ("fake" / "playwright"), if any. */
  browserMode: string | null
  /** Sandbox implementation reported by the backend ("docker" / "local"), if any. */
  sandboxMode: string | null
  /** Model/provider label when reported, for display only. */
  provider: string | null
}

const MOCK_TRUE_KEYS = [
  'mock_llm',
  'llm_mock',
  'mock_provider',
  'is_mock',
  'using_mock',
  'mock',
  'mock_model',
] as const

const MOCK_STRING_VALUES = new Set(['mock', 'mockprovider', 'fake', 'scripted'])

function pickString(obj: Record<string, unknown>, keys: readonly string[]): string | null {
  for (const key of keys) {
    const value = obj[key]
    if (typeof value === 'string' && value.trim().length > 0) return value.trim()
  }
  return null
}

function pickBoolean(obj: Record<string, unknown>, keys: readonly string[]): boolean | undefined {
  for (const key of keys) {
    const value = obj[key]
    if (typeof value === 'boolean') return value
  }
  return undefined
}

/**
 * AW-11: tolerate several backend shapes while the stats contract settles.
 * Returns null fields when the backend does not expose runtime modes yet, so the
 * UI simply stays silent instead of inventing a claim.
 */
export function extractRuntimeModes(stats: Stats | null | undefined): ResolvedRuntimeModes {
  const empty: ResolvedRuntimeModes = {
    mockLlm: null,
    browserMode: null,
    sandboxMode: null,
    provider: null,
  }
  if (!stats) return empty
  const top = stats as unknown as Record<string, unknown>
  const nestedCandidates: Record<string, unknown>[] = []
  for (const key of ['runtime', 'runtime_mode', 'runtimeMode', 'modes']) {
    const value = top[key]
    if (value != null && typeof value === 'object' && !Array.isArray(value)) {
      nestedCandidates.push(value as Record<string, unknown>)
    }
  }
  const sources = [top, ...nestedCandidates]

  let mockLlm: boolean | null = null
  for (const source of sources) {
    const explicit = pickBoolean(source, MOCK_TRUE_KEYS)
    if (explicit !== undefined) {
      mockLlm = explicit
      break
    }
  }
  if (mockLlm === null) {
    for (const source of sources) {
      const provider = pickString(source, ['llm_provider', 'provider', 'llm_mode', 'model_mode'])
      if (provider && MOCK_STRING_VALUES.has(provider.toLowerCase())) {
        mockLlm = true
        break
      }
    }
  }

  const browserMode =
    pickString(top, ['browser_mode']) ??
    nestedCandidates.map((s) => pickString(s, ['browser_mode', 'browser'])).find(Boolean) ??
    null
  const sandboxMode =
    pickString(top, ['sandbox_mode']) ??
    nestedCandidates.map((s) => pickString(s, ['sandbox_mode', 'sandbox'])).find(Boolean) ??
    null
  const provider =
    pickString(top, ['llm_provider', 'provider', 'llm_model']) ??
    nestedCandidates
      .map((s) => pickString(s, ['llm_provider', 'provider', 'llm_model']))
      .find(Boolean) ??
    null

  return { mockLlm, browserMode, sandboxMode, provider }
}

export const BROWSER_MODE_LABEL: Record<string, string> = {
  fake: '假浏览器（内置 fixture）',
  playwright: '真实浏览器（Chromium）',
}

export const SANDBOX_MODE_LABEL: Record<string, string> = {
  docker: 'Docker 隔离沙箱',
  local: '本地降级（无隔离）',
}

export function browserModeLabel(mode: string): string {
  return BROWSER_MODE_LABEL[mode.toLowerCase()] ?? mode
}

export function sandboxModeLabel(mode: string): string {
  return SANDBOX_MODE_LABEL[mode.toLowerCase()] ?? mode
}
