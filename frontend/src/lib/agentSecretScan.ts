/**
 * Lightweight, advisory-only secret scanner for user-authored system prompts.
 * It never blocks saving and never repeats the matched secret in its warning.
 */
const SECRET_PATTERNS: { label: string; re: RegExp }[] = [
  { label: 'OpenAI/兼容接口密钥（sk-…）', re: /\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}\b/ },
  { label: '服务 API key（awb_…）', re: /\bawb_[A-Za-z0-9_-]{12,}\b/ },
  { label: 'AWS Access Key（AKIA…）', re: /\bAKIA[0-9A-Z]{16}\b/ },
  { label: 'GitHub Token（ghp_/gho_/…）', re: /\bgh[pousr]_[A-Za-z0-9]{20,}\b/ },
  {
    label: '疑似凭据赋值（key/secret/token = …）',
    re: /\b(?:api[_-]?key|secret|password|token)\s*[:=]\s*["']?[A-Za-z0-9_\-.]{12,}/i,
  },
]

export function scanPromptForSecrets(text: string): string[] {
  if (!text) return []
  return SECRET_PATTERNS.filter(({ re }) => re.test(text)).map(({ label }) => label)
}
