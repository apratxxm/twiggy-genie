import { describe, expect, it } from 'vitest'
import { readTurn } from '../src/api'
import { SseParser } from '../src/sse'
import type { ChatEvent } from '../src/types'

const bytes = (text: string) => new TextEncoder().encode(text)
const wire = 'event: text\ndata: {"delta":"मसाला ₹300 🌶"}\n\nevent: done\ndata: {}\n\n'
const expected = [
  { event: 'text', data: '{"delta":"मसाला ₹300 🌶"}' },
  { event: 'done', data: '{}' },
]

const stream = (chunks: Uint8Array[], fail = false) =>
  new ReadableStream<Uint8Array>({
    pull(controller) {
      const next = chunks.shift()
      if (next) controller.enqueue(next)
      else if (fail) controller.error(new TypeError('network error'))
      else controller.close()
    },
  })

describe('SseParser', () => {
  it('reads events split at every byte, inside multi-byte characters too', () => {
    const all = bytes(wire)
    for (let cut = 1; cut < all.length; cut++) {
      const parser = new SseParser()
      expect([...parser.push(all.slice(0, cut)), ...parser.push(all.slice(cut))]).toEqual(expected)
    }
  })

  it('reads one byte at a time', () => {
    const parser = new SseParser()
    const out = [...bytes(wire)].flatMap((b) => parser.push(Uint8Array.of(b)))
    expect(out).toEqual(expected)
  })

  it('handles CRLF split between chunks, comments and multi-line data', () => {
    const parser = new SseParser()
    expect(parser.push(bytes(': ping\r\nevent: a\r'))).toEqual([])
    expect(parser.push(bytes('\ndata: 1\r\ndata: 2\r\n\r\n'))).toEqual([{ event: 'a', data: '1\n2' }])
  })

  it('holds back an event that never finished', () => {
    expect(new SseParser().push(bytes('event: done\ndata: {}\n'))).toEqual([])
  })
})

describe('readTurn', () => {
  const read = async (body: ReadableStream<Uint8Array>) => {
    const seen: ChatEvent['type'][] = []
    const finished = await readTurn(body, (e) => seen.push(e.type))
    return { finished, seen }
  }

  it('is finished only when done arrives', async () => {
    expect(await read(stream([bytes(wire)]))).toEqual({ finished: true, seen: ['text', 'done'] })
  })

  it('reports a stream that ends early', async () => {
    expect(await read(stream([bytes('event: text\ndata: {"delta":"a"}\n\nevent: done\nda')]))).toEqual({
      finished: false,
      seen: ['text'],
    })
  })

  it('reports a stream that errors', async () => {
    expect(await read(stream([bytes('event: text\ndata: {"delta":"a"}\n\n')], true))).toEqual({
      finished: false,
      seen: ['text'],
    })
  })
})
