/**
 * FE-08: incremental Server-Sent Events parser following the WHATWG HTML
 * "server-sent events" event stream interpretation rules:
 * - lines end with CRLF, LF or CR (a CR at a chunk boundary may be half of a
 *   CRLF split across chunks, so it is held back until more data arrives);
 * - `field: value` strips at most ONE leading space from the value;
 * - `data:` lines accumulate and are joined with "\n" on dispatch;
 * - `event:` sets the event type (defaults to "message"), `id:` sets the last
 *   event id (ignored when it contains NUL), `retry:` sets the reconnection
 *   time when the value is all ASCII digits;
 * - lines starting with ":" are comments and are ignored;
 * - an empty line dispatches the buffered event; empty data is not dispatched.
 */

export interface SSEMessage {
  event: string
  data: string
  id: string
  /** Server-requested reconnection delay in ms, when a valid `retry:` arrived. */
  retry?: number
}

export class SSEParser {
  private buffer = ''
  private dataLines: string[] = []
  private eventType = ''
  private lastEventId = ''
  private retry: number | undefined

  constructor(private readonly onMessage: (message: SSEMessage) => void) {}

  /** Last valid `retry:` value in ms (applies even without a dispatched event). */
  get retryMs(): number | undefined {
    return this.retry
  }

  /** Feed a decoded chunk; incomplete trailing lines stay buffered. */
  feed(chunk: string): void {
    this.buffer += chunk
    let start = 0
    for (let i = 0; i < this.buffer.length; i += 1) {
      const char = this.buffer[i]
      if (char !== '\r' && char !== '\n') continue
      // A trailing CR might be the first half of a CRLF across chunks.
      if (char === '\r' && i === this.buffer.length - 1) break
      const line = this.buffer.slice(start, i)
      if (char === '\r' && this.buffer[i + 1] === '\n') i += 1
      this.processLine(line)
      start = i + 1
    }
    this.buffer = this.buffer.slice(start)
  }

  /**
   * Signal end of stream: a trailing lone CR still terminates its line;
   * any other unterminated remainder is discarded per spec.
   */
  finish(): void {
    if (this.buffer.endsWith('\r')) {
      this.processLine(this.buffer.slice(0, -1))
    }
    this.buffer = ''
  }

  private processLine(line: string): void {
    if (line === '') {
      this.dispatch()
      return
    }
    if (line.startsWith(':')) return // comment (e.g. sse-starlette ping)
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    switch (field) {
      case 'data':
        this.dataLines.push(value)
        break
      case 'event':
        this.eventType = value
        break
      case 'id':
        if (!value.includes('\0')) this.lastEventId = value
        break
      case 'retry':
        if (/^\d+$/.test(value)) this.retry = Number.parseInt(value, 10)
        break
      default:
        break // unknown fields are ignored per spec
    }
  }

  private dispatch(): void {
    const data = this.dataLines.join('\n')
    const event = this.eventType
    this.dataLines = []
    this.eventType = ''
    if (data === '') return
    this.onMessage({ event: event || 'message', data, id: this.lastEventId, retry: this.retry })
  }
}
