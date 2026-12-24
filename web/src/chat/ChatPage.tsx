import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from '../api'
import { avoidingLine, orderLine, rupees, statusLabel } from '../format'
import { starters } from '../starters'
import type { Profile, Weather } from '../types'
import type { Group } from '../useGroup'
import { useTracking } from '../useTracking'
import { Composer } from './Composer'
import { Message, type CardActions } from './Message'
import { isCardStale, isLocked } from './reducer'
import { lastOrder, Ticket } from './Ticket'
import type { Chat } from './useChat'
import { canSpeak, recognitionClass, speak } from './voice'

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export function ChatPage({ chat, profile, group }: { chat: Chat; profile: Profile; group: Group }) {
  const { state } = chat
  const locked = isLocked(state)
  const placed = lastOrder(state.messages)
  const tracking = useTracking(placed?.order ?? null)
  const sheet = useRef<HTMLDialogElement>(null)
  const [aloud, setAloud] = useState(() => localStorage.getItem('speak') === 'yes')
  const [voiceLanguage, setVoiceLanguage] = useState('en-IN')
  const [announcement, setAnnouncement] = useState('')
  const spoken = useRef(chat.finished)
  const atBottom = useRef(true)
  const [weather, setWeather] = useState<Weather>(null)

  useEffect(() => {
    void chat.refreshCart()
  }, [chat.refreshCart])

  // Only one suggestion uses it, so a failure is silent.
  useEffect(() => {
    api.weather().then(
      (answer) => setWeather(answer.state),
      () => {},
    )
  }, [])

  // Announce a reply once, whole, when its turn ends. Word by word would be noise.
  useEffect(() => {
    if (spoken.current === chat.finished) return
    spoken.current = chat.finished
    const last = state.messages[state.messages.length - 1]
    if (last?.role !== 'assistant') return
    const parts = [last.text, last.confirm?.question, last.order && orderLine(last.order)]
    const said = [...new Set(parts.filter(Boolean))].join(' ')
    setAnnouncement(said)
    if (aloud && canSpeak() && said) speak(said)
  }, [chat.finished, state.messages, aloud])

  // Follow the reply, unless the reader has scrolled up.
  useEffect(() => {
    const onScroll = () => {
      atBottom.current = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 80
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])
  useLayoutEffect(() => {
    if (state.phase === 'streaming' && state.liveTurn === null) atBottom.current = true
    if (atBottom.current && state.messages.length) window.scrollTo(0, document.documentElement.scrollHeight)
  }, [state.messages, state.phase, state.liveTurn])

  // The newest copy of the pending card is the one with buttons.
  const pendingAt = state.pending
    ? state.messages.map((m) => m.confirm?.confirmation_id).lastIndexOf(state.pending.confirmation_id)
    : -1
  const actions: CardActions = {
    locked,
    stale: isCardStale(state),
    avoiding: state.cart?.avoiding ?? [],
    answer: (yes) => void chat.send({ yes }),
  }

  const cart = state.cart
  const summary = !cart
    ? 'Your bill'
    : cart.items.length
      ? `Your bill: ${plural(cart.items.reduce((n, i) => n + i.quantity, 0), 'item')}, ${rupees(cart.total)}`
      : tracking.order && placed
        ? `Your order: ${statusLabel(tracking.order.status)}`
        : `Your bill: empty${cart.avoiding.length ? `. ${avoidingLine(cart.avoiding).checked}` : ''}`

  const ticket = (
    <Ticket
      chat={chat}
      profile={profile}
      group={group}
      placed={placed}
      order={tracking.order}
      onOrderChange={tracking.update}
    />
  )
  // On a phone the ticket lives in the sheet, so it is only in the page once.
  const wide = useWide()

  return (
    <div className="chat">
      <h1 className="visually-hidden">Chat with Genie</h1>
      <div className="conversation">
        <div className="chat-tools">
          {canSpeak() && (
            <label className="check">
              <input
                type="checkbox"
                checked={aloud}
                onChange={(e) => {
                  setAloud(e.target.checked)
                  localStorage.setItem('speak', e.target.checked ? 'yes' : 'no')
                  if (!e.target.checked) window.speechSynthesis.cancel()
                }}
              />
              Read aloud
            </label>
          )}
          {recognitionClass() && (
            <select aria-label="Voice language" value={voiceLanguage} onChange={(e) => setVoiceLanguage(e.target.value)}>
              <option value="en-IN">Voice: English</option>
              <option value="hi-IN">Voice: हिंदी</option>
            </select>
          )}
          {state.messages.length > 0 && (
            <button type="button" className="link" disabled={locked} onClick={chat.startNew}>
              New chat
            </button>
          )}
        </div>

        <div className="messages">
          {state.loaded && state.messages.length === 0 && (
            <div className="empty">
              <h2 className="ask">What would you like to eat?</h2>
              <ul>
                {starters(new Date().getHours(), weather).map((text, i) => (
                  <li key={i}>
                    <button type="button" className="link starter" disabled={locked} onClick={() => chat.send({ message: text })}>
                      {text}
                    </button>
                  </li>
                ))}
              </ul>
              {weather && (
                <p className="quiet">
                  Weather from{' '}
                  <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">
                    Open-Meteo
                  </a>
                </p>
              )}
            </div>
          )}
          {!state.loaded && !state.notice && <p className="quiet">Loading your chat…</p>}
          {state.messages.map((m, i) => (
            <Message
              key={`${i}-${m.role}`}
              message={m}
              card={i === pendingAt ? actions : null}
              streaming={state.phase === 'streaming' && i === state.messages.length - 1}
            />
          ))}
          {state.phase === 'recovering' && (
            <p className="warn" role="status">
              The connection dropped. Checking what happened…
            </p>
          )}
          {state.serverBusy && state.phase === 'idle' && (
            <p className="quiet" role="status">
              Genie is still working on your last message…
            </p>
          )}
        </div>

        <div className="visually-hidden" aria-live="polite">
          {announcement}
        </div>

        <div className="dock">
          {state.notice && (
            <p className={state.notice.tone === 'error' ? 'bad' : 'warn'} role="alert">
              {state.notice.text}
            </p>
          )}
          {!wide && (
            <button type="button" className="bill-bar" aria-haspopup="dialog" onClick={() => sheet.current?.showModal()}>
              <span>{summary}</span>
              <span className="open">Open</span>
            </button>
          )}
          <Composer locked={locked} voiceLanguage={voiceLanguage} restored={chat.restored} onSend={(text) => void chat.send({ message: text })} />
        </div>
      </div>

      {wide ? (
        <aside className="side">{ticket}</aside>
      ) : (
        <dialog
          ref={sheet}
          className="sheet"
          aria-label="Your bill"
          onClick={(e) => e.target === e.currentTarget && e.currentTarget.close()}
        >
          <div className="sheet-body">
            <button type="button" className="link close" onClick={() => sheet.current?.close()}>
              Close
            </button>
            {state.notice?.tone === 'error' && <p className="bad">{state.notice.text}</p>}
            {ticket}
          </div>
        </dialog>
      )}
    </div>
  )
}

function useWide() {
  const query = '(min-width: 860px)'
  const [wide, setWide] = useState(() => matchMedia(query).matches)
  useEffect(() => {
    const media = matchMedia(query)
    const change = () => setWide(media.matches)
    media.addEventListener('change', change)
    return () => media.removeEventListener('change', change)
  }, [])
  return wide
}
