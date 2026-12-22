import type { ReactNode } from 'react'

// Model text becomes React text nodes only: no HTML, no links. Just lists and bold.

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*\n]+\*\*)/).map((part, i) =>
    part.length > 4 && part.startsWith('**') && part.endsWith('**') ? <strong key={i}>{part.slice(2, -2)}</strong> : part,
  )
}

export function Markdown({ text }: { text: string }) {
  const blocks: { list: boolean; lines: string[] }[] = []
  let gap = true
  for (const line of text.split('\n')) {
    if (!line.trim()) {
      gap = true
      continue
    }
    const item = /^\s*(?:[-*]|\d+\.)\s+(.*)$/.exec(line)
    const last = blocks[blocks.length - 1]
    if (!gap && last && last.list === Boolean(item)) last.lines.push(item ? item[1] : line)
    else blocks.push({ list: Boolean(item), lines: [item ? item[1] : line] })
    gap = false
  }
  return (
    <>
      {blocks.map((block, i) =>
        block.list ? (
          <ul key={i}>
            {block.lines.map((line, j) => (
              <li key={j}>{inline(line)}</li>
            ))}
          </ul>
        ) : (
          <p key={i}>{inline(block.lines.join('\n'))}</p>
        ),
      )}
    </>
  )
}
