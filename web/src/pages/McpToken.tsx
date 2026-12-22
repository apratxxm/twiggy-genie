import { useState } from 'react'
import { api } from '../api'

function Copy({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false)
  const [failed, setFailed] = useState(false)
  return (
    <div className="copy">
      <p className="strong">{label}</p>
      <pre tabIndex={0} aria-label={label}>
        {text}
      </pre>
      <button
        type="button"
        className="button"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(text)
            setCopied(true)
          } catch {
            setFailed(true)
          }
        }}
      >
        {copied ? 'Copied' : 'Copy'}
      </button>
      {failed && <p className="warn">Couldn't copy. Select the text instead.</p>}
    </div>
  )
}

export function McpToken() {
  // Held only here: the server keeps a hash and can't show it again.
  const [token, setToken] = useState('')
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const url = `${location.origin}/mcp`
  const shown = token || 'YOUR_TOKEN'
  const command = `claude mcp add --transport http twiggy ${url} --header "Authorization: Bearer ${shown}"`
  const config = JSON.stringify(
    { mcpServers: { twiggy: { type: 'http', url, headers: { Authorization: `Bearer ${shown}` } } } },
    null,
    2,
  )

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setMessage(null)
    try {
      await action()
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message })
    }
    setBusy(false)
  }

  return (
    <section>
      <h2>Use Twiggy from your own assistant</h2>
      <p>
        Create a token and add it to Claude or any app that supports MCP. A new token replaces the old one. Treat it like a
        password.
      </p>
      <div className="row">
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => run(async () => setToken((await api.newMcpToken()).token))}
        >
          Create token
        </button>
        <button
          type="button"
          className="button danger"
          disabled={busy}
          onClick={() =>
            run(async () => {
              await api.revokeMcpToken()
              setToken('')
              setMessage({ ok: true, text: 'Token revoked. Apps using it can no longer connect.' })
            })
          }
        >
          Revoke token
        </button>
      </div>
      {message && (
        <p className={message.ok ? 'good' : 'bad'} role="status">
          {message.text}
        </p>
      )}
      {token && (
        <>
          <p className="warn" role="status">
            Copy it now. It is shown only once.
          </p>
          <Copy key={token} label="Your token" text={token} />
        </>
      )}
      <Copy key={command} label="Claude Code command" text={command} />
      <Copy key={config} label="JSON configuration" text={config} />
    </section>
  )
}
