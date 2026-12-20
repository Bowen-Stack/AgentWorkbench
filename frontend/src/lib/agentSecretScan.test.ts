import { describe, expect, it } from 'vitest'
import { scanPromptForSecrets } from './agentSecretScan'

describe('scanPromptForSecrets', () => {
  it('returns no warnings for ordinary prompts', () => {
    expect(scanPromptForSecrets('')).toEqual([])
    expect(scanPromptForSecrets('你是一个简洁的中文研究助手，请保留引用 URL。')).toEqual([])
  })

  it('warns on common key shapes without blocking', () => {
    expect(scanPromptForSecrets(`key ${'sk-'}${'a'.repeat(24)}`)).toHaveLength(1)
    expect(scanPromptForSecrets(`awb_${'b'.repeat(16)}`)).toHaveLength(1)
    expect(scanPromptForSecrets(`api_key = ${'c'.repeat(16)}`)).toHaveLength(1)
    expect(scanPromptForSecrets(`AKIA${'D'.repeat(16)}`)).toHaveLength(1)
  })
})
