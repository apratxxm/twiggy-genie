import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api } from '../api'
import { allergenName, list, rupees } from '../format'
import type { GuestMenu } from '../types'
import { useVisiblePoll } from '../useGroup'

// The server checks the same: letters of any script and their marks (4 in a row at most), joiners
// inside a word, spaces, hyphens, apostrophes. No lookbehind: Safari before 16.4 can't load a page that has one.
const NAME =
  /^(?=.*\p{L})(?!.*(?:\p{M}[\u200c\u200d]?){5})(?![\u200c\u200d])(?!.*[ '’-][\u200c\u200d])(?!.*[\u200c\u200d](?![\p{L}\p{M}]))[\p{L}\p{M}\u200c\u200d '’-]{1,20}$/u
const VEG: Record<string, string> = { veg: 'Veg', egg: 'Egg', nonveg: 'Non-veg' }

/** One line for each friend and dish, however many taps it took. */
function totals(picks: GuestMenu['picks']) {
  const found = new Map<string, GuestMenu['picks'][number]>()
  for (const pick of picks) {
    const key = JSON.stringify([pick.guest_name, pick.dish_name])
    const quantity = (found.get(key)?.quantity ?? 0) + pick.quantity
    found.set(key, { ...pick, quantity })
  }
  return [...found]
}

/** What a friend sees from a shared link. */
export function GroupOrder({ token }: { token: string }) {
  const [menu, setMenu] = useState<GuestMenu | null>(null)
  const [closed, setClosed] = useState('')
  const [offline, setOffline] = useState('')
  const [name, setName] = useState(() => sessionStorage.getItem('friend-name') ?? '')
  const [note, setNote] = useState<{ dishId: string; ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const nameBox = useRef<HTMLInputElement>(null)
  const added = useRef<HTMLElement>(null)

  const failed = useCallback((error: ApiError) => {
    if (error.code === 'LINK_NOT_FOUND') setClosed(error.message)
    else setOffline(error.message)
  }, [])
  const load = useCallback(async () => {
    try {
      setMenu(await api.guestMenu(token))
      setOffline('')
    } catch (error) {
      failed(error as ApiError)
    }
  }, [token, failed])
  useEffect(() => {
    void load()
  }, [load])
  useVisiblePoll(load, !closed)

  const add = async (dishId: string) => {
    if (!NAME.test(name.trim())) {
      setNote({ dishId, ok: false, text: 'First type your name above, using letters.' })
      nameBox.current?.focus()
      return
    }
    setBusy(true)
    setNote(null)
    try {
      setMenu(await api.guestAdd(token, name.trim(), dishId))
      setOffline('')
      setNote({ dishId, ok: true, text: 'Added.' })
    } catch (error) {
      if ((error as ApiError).code === 'LINK_NOT_FOUND') failed(error as ApiError)
      else setNote({ dishId, ok: false, text: (error as Error).message })
    }
    setBusy(false)
  }

  const header = (
    <header>
      <span className="name">Twiggy Genie</span>
    </header>
  )
  if (closed || !menu)
    return (
      <>
        {header}
        <main className="narrow">
          {closed ? (
            <>
              <h1>Link closed</h1>
              <p>{closed}</p>
            </>
          ) : offline ? (
            <>
              <p className="bad" role="alert">
                {offline}
              </p>
              <button type="button" className="button" onClick={load}>
                Try again
              </button>
            </>
          ) : (
            <p className="quiet">Loading the menu…</p>
          )}
        </main>
      </>
    )

  const picks = totals(menu.picks)
  const count = menu.picks.reduce((sum, pick) => sum + pick.quantity, 0)
  return (
    <>
      {header}
      <main className="group">
        <div className="group-menu">
          <h1>{menu.restaurant_name}</h1>
          <p>Add dishes to your friend's order. Your friend checks it and places it.</p>
          <p className="quiet">
            Your friend's food rules limit this list. Twiggy doesn't check your allergies, so read what each dish contains.
          </p>
          <label>
            Your name
            <input
              ref={nameBox}
              value={name}
              maxLength={20}
              autoComplete="given-name"
              onChange={(e) => {
                setName(e.target.value)
                sessionStorage.setItem('friend-name', e.target.value)
              }}
            />
          </label>
          {offline && (
            <p className="warn offline" role="alert">
              {offline}
            </p>
          )}
          {menu.dishes.length === 0 && <p>Nothing can be added right now.</p>}
          <ul className="lines">
            {menu.dishes.map((dish) => (
              <li key={dish.dish_id} className="line">
                <span className="strong">{dish.name}</span>
                <span className="amount">{rupees(dish.price)}</span>
                <span className="quiet">
                  {VEG[dish.veg_type] ?? dish.veg_type}.{' '}
                  {dish.allergens.length ? `Has ${list(dish.allergens.map(allergenName))}` : 'No allergens listed'}
                </span>
                <button
                  type="button"
                  className="button"
                  aria-label={`Add ${dish.name}`}
                  disabled={busy}
                  onClick={() => add(dish.dish_id)}
                >
                  Add
                </button>
                {note?.dishId === dish.dish_id && (
                  <span className={note.ok ? 'good added' : 'bad added'} role="status">
                    {note.text}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>

        <section ref={added} className="ticket" aria-label="Added by friends">
          <h2>Added by friends</h2>
          {picks.length === 0 ? (
            <p className="quiet">Nothing yet.</p>
          ) : (
            <ul className="lines">
              {picks.map(([key, pick]) => (
                <li key={key} className="line settle">
                  <span>
                    {pick.quantity} × {pick.dish_name}
                  </span>
                  <span className="quiet">{pick.guest_name}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <div className="dock">
          <button type="button" className="bill-bar" onClick={() => added.current?.scrollIntoView()}>
            <span>Added by friends: {count}</span>
            <span className="open">See</span>
          </button>
        </div>
      </main>
    </>
  )
}
