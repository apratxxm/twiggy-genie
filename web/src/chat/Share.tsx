import { useState } from 'react'
import { clock } from '../format'
import type { Group } from '../useGroup'

/** Under the bill: let friends add to it from a link. */
export function Share({ group }: { group: Group }) {
  const { state, url, busy, error } = group
  const [copied, setCopied] = useState('')
  const [failed, setFailed] = useState('')
  if (!state) return null
  const open = state.status === 'open'

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url)
      setCopied(url)
    } catch {
      setFailed(url)
    }
  }

  return (
    <div className="ticket-share">
      {open && state.expires_at && <p>Friends can add dishes until {clock(new Date(state.expires_at))}.</p>}
      {url && (
        <>
          <p className="quiet">They see only the dishes allowed for this order. You still place it.</p>
          <input readOnly aria-label="Link for friends" value={url} onFocus={(e) => e.target.select()} />
          <button type="button" className="button" onClick={copy}>
            {copied === url ? 'Copied' : 'Copy link'}
          </button>
          {failed === url && <p className="warn">Couldn't copy. Select the link instead.</p>}
        </>
      )}
      {state.status === 'expired' && <p className="quiet">The link for friends has run out.</p>}
      <div className="row">
        {!url && (
          <button type="button" className="link" disabled={busy} onClick={group.share}>
            {open ? 'Make a new link' : 'Share with friends'}
          </button>
        )}
        {open && (
          <button type="button" className="link" disabled={busy} onClick={group.stop}>
            Stop sharing
          </button>
        )}
      </div>
      {error && (
        <p className="bad" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
