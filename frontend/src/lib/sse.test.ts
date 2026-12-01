import { describe, expect, it } from 'vitest'
import { SSEParser, type SSEMessage } from './sse'

function collect(chunks: string[], finish = true): SSEMessage[] {
  const messages: SSEMessage[] = []
  const parser = new SSEParser((message) => messages.push(message))
  for (const chunk of chunks) parser.feed(chunk)
  if (finish) parser.finish()
  return messages
}

describe('SSEParser (FE-08, WHATWG event stream rules)', () => {
  it('parses a simple data frame', () => {
    expect(collect(['data: hello\n\n'])).toEqual([
      { event: 'message', data: 'hello', id: '', retry: undefined },
    ])
  })

  it('joins multi-line data with newlines, not empty strings', () => {
    const messages = collect(['data: line1\ndata: line2\ndata: line3\n\n'])
    expect(messages[0].data).toBe('line1\nline2\nline3')
  })

  it('strips only ONE leading space from values', () => {
    const messages = collect(['data:  two spaces\n\n'])
    expect(messages[0].data).toBe(' two spaces')
  })

  it('handles CRLF and lone CR line endings', () => {
    expect(collect(['data: a\r\n\r\n'])[0].data).toBe('a')
    expect(collect(['data: b\r\r'])[0].data).toBe('b')
  })

  it('handles a CRLF split across chunks', () => {
    const messages = collect(['data: split\r', '\n\r', '\n'])
    expect(messages).toHaveLength(1)
    expect(messages[0].data).toBe('split')
  })

  it('buffers incomplete chunks until the frame completes', () => {
    const messages: SSEMessage[] = []
    const parser = new SSEParser((message) => messages.push(message))
    parser.feed('data: par')
    parser.feed('tial\n')
    expect(messages).toHaveLength(0)
    parser.feed('\n')
    expect(messages).toHaveLength(1)
    expect(messages[0].data).toBe('partial')
  })

  it('ignores comment lines (sse-starlette ping)', () => {
    expect(collect([': ping\n\ndata: real\n\n'])).toHaveLength(1)
  })

  it('reads event, id and retry fields', () => {
    const messages = collect(['event: task.completed\nid: 7\nretry: 2500\ndata: {}\n\n'])
    expect(messages[0]).toEqual({ event: 'task.completed', data: '{}', id: '7', retry: 2500 })
  })

  it('persists the last event id across frames and ignores NUL ids', () => {
    const messages = collect(['id: 3\ndata: a\n\ndata: b\n\nid: x\0y\ndata: c\n\n'])
    expect(messages.map((m) => m.id)).toEqual(['3', '3', '3'])
  })

  it('ignores non-numeric retry values', () => {
    const messages = collect(['retry: 10s\ndata: a\n\n'])
    expect(messages[0].retry).toBeUndefined()
  })

  it('does not dispatch empty data and resets the event type', () => {
    const messages = collect(['event: ghost\n\ndata: real\n\n'])
    expect(messages).toHaveLength(1)
    expect(messages[0].event).toBe('message')
  })

  it('treats a field without colon as empty value; empty data is not dispatched', () => {
    expect(collect(['data\n\n'])).toHaveLength(0)
    expect(collect(['data: x\ndata\n\n'])[0].data).toBe('x\n')
  })

  it('ignores unknown fields', () => {
    const messages = collect(['foo: bar\ndata: ok\n\n'])
    expect(messages[0].data).toBe('ok')
  })

  it('discards an unterminated trailing line at end of stream', () => {
    expect(collect(['data: complete\n\ndata: unterminated'])).toHaveLength(1)
  })
})
