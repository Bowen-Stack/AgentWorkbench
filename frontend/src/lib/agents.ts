/** Bright indicator colors — only for LEDs, bars and blips, never for text on light panels. */
export const AGENT_COLORS: Record<string, string> = {
  supervisor: '#FFB86B',
  researcher: '#00E5FF',
  coder: '#FF3D81',
  reviewer: '#8B5CF6',
}

/** Dark text variants (FE-01): all >= 4.5:1 on paper/card for WCAG AA. */
export const AGENT_TEXT_COLORS: Record<string, string> = {
  supervisor: '#92400e',
  researcher: '#0e7490',
  coder: '#be123c',
  reviewer: '#6d28d9',
}

export const AGENT_ORDER = ['supervisor', 'researcher', 'coder', 'reviewer'] as const
