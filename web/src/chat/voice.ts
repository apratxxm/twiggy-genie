import { useEffect, useRef, useState } from 'react'

// The Web Speech API isn't in TypeScript's DOM types.
interface Recognition {
  lang: string
  interimResults: boolean
  start(): void
  stop(): void
  abort(): void
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
  onerror: ((event: { error: string }) => void) | null
  onend: (() => void) | null
}
type SpeechWindow = Window & {
  SpeechRecognition?: new () => Recognition
  webkitSpeechRecognition?: new () => Recognition
}

export const recognitionClass = () =>
  (window as SpeechWindow).SpeechRecognition ?? (window as SpeechWindow).webkitSpeechRecognition

/** Listens once and hands the words to the caller. It never sends anything. */
export function useVoice(onWords: (words: string) => void) {
  const [listening, setListening] = useState(false)
  const [error, setError] = useState('')
  const current = useRef<Recognition | null>(null)

  useEffect(() => () => current.current?.abort(), [])

  function toggle(lang: string) {
    const Class = recognitionClass()
    if (!Class) return
    if (listening) return current.current?.stop()
    const recognition = new Class()
    recognition.lang = lang
    recognition.interimResults = false
    recognition.onresult = (event) =>
      onWords(
        Array.from(event.results, (r) => r[0].transcript)
          .join(' ')
          .trim(),
      )
    recognition.onerror = (event) =>
      setError(event.error === 'not-allowed' ? 'Allow the microphone to use voice.' : "Didn't catch that. Try again.")
    recognition.onend = () => setListening(false)
    current.current = recognition
    setError('')
    setListening(true)
    recognition.start()
  }

  return { supported: Boolean(recognitionClass()), listening, error, toggle }
}

export const canSpeak = () => 'speechSynthesis' in window

export function speak(text: string) {
  window.speechSynthesis.cancel()
  const utterance = new SpeechSynthesisUtterance(text.replace(/\*\*/g, ''))
  utterance.lang = /[\u0900-\u097F]/.test(text) ? 'hi-IN' : 'en-IN'
  window.speechSynthesis.speak(utterance)
}
