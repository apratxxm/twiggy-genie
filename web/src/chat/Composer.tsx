import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useVoice } from './voice'

const MAX = 1000

interface Props {
  locked: boolean
  restored: { text: string } | null
  onSend: (text: string) => void
}

export function Composer({ locked, restored, onSend }: Props) {
  const [text, setText] = useState('')
  const [lang, setLang] = useState('en-IN')
  const box = useRef<HTMLTextAreaElement>(null)
  const voice = useVoice((words) => {
    setText((old) => `${old} ${words}`.trim().slice(0, MAX))
    box.current?.focus()
  })

  useEffect(() => {
    if (restored) setText((old) => old || restored.text)
  }, [restored])

  // Grow with the text.
  useEffect(() => {
    const element = box.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${element.scrollHeight + 2}px`
  }, [text])

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (locked || !text.trim()) return
    onSend(text)
    setText('')
  }

  function onKeyDown(event: KeyboardEvent) {
    // isComposing: Enter is picking a word in a Hindi keyboard, not sending.
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) submit(event)
  }

  return (
    <form className="composer" onSubmit={submit}>
      <label htmlFor="message" className="visually-hidden">
        Message to Genie
      </label>
      <textarea
        id="message"
        ref={box}
        rows={1}
        maxLength={MAX}
        value={text}
        placeholder="What would you like?"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
      />
      <div className="composer-buttons">
        {voice.supported && (
          <>
            <label htmlFor="voice-language" className="visually-hidden">
              Voice language
            </label>
            <select id="voice-language" value={lang} onChange={(e) => setLang(e.target.value)}>
              <option value="en-IN">English</option>
              <option value="hi-IN">हिंदी</option>
            </select>
            <button type="button" className="button" aria-pressed={voice.listening} onClick={() => voice.toggle(lang)}>
              {voice.listening ? 'Stop' : 'Speak'}
            </button>
          </>
        )}
        <button type="submit" className="button primary send" disabled={locked || !text.trim()}>
          Send
        </button>
      </div>
      {voice.error && (
        <p className="warn" role="alert">
          {voice.error}
        </p>
      )}
    </form>
  )
}
