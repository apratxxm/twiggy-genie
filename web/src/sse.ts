export interface SseEvent {
  event: string
  data: string
}

/** Turns bytes, split anywhere, into server-sent events. */
export class SseParser {
  private decoder = new TextDecoder()
  private buffer = ''
  private event = ''
  private data: string[] = []

  push(chunk: Uint8Array): SseEvent[] {
    // stream: true keeps half a multi-byte character for the next chunk.
    this.buffer += this.decoder.decode(chunk, { stream: true })
    const out: SseEvent[] = []
    for (;;) {
      const match = /\r\n|\n|\r(?!$)/.exec(this.buffer)
      if (!match) return out
      const line = this.buffer.slice(0, match.index)
      this.buffer = this.buffer.slice(match.index + match[0].length)
      if (line === '') {
        if (this.data.length) out.push({ event: this.event || 'message', data: this.data.join('\n') })
        this.event = ''
        this.data = []
        continue
      }
      const colon = line.indexOf(':')
      const field = colon < 0 ? line : line.slice(0, colon)
      const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '')
      if (field === 'event') this.event = value
      else if (field === 'data') this.data.push(value)
    }
  }
}
