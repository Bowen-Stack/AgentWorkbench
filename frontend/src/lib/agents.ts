/**
 * Four agent line inks — the transit network's named lines.
 * AGENT_COLORS: saturated line inks for strokes, bars, stations and blips.
 * AGENT_TEXT_COLORS: brightened variants that hold WCAG AA on the enamel panels.
 */
export const AGENT_COLORS: Record<string, string> = {
  supervisor: '#3FA66A',
  researcher: '#E4573D',
  coder: '#3E7BFA',
  reviewer: '#E8A33D',
}

export const AGENT_TEXT_COLORS: Record<string, string> = {
  supervisor: '#6fcf97',
  researcher: '#ff8a75',
  coder: '#7fb0ff',
  reviewer: '#f2be6b',
}

export const AGENT_ORDER = ['supervisor', 'researcher', 'coder', 'reviewer'] as const

/** Chinese line names for legends and labels. */
export const AGENT_LABELS: Record<string, string> = {
  supervisor: '督导',
  researcher: '采集',
  coder: '执行',
  reviewer: '评审',
}
