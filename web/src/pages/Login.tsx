import { useState, type FormEvent } from 'react'
import { api } from '../api'
import type { Profile } from '../types'

export function Login({ onIn }: { onIn: (profile: Profile) => void }) {
  const [mode, setMode] = useState<'login' | 'signup'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const signup = mode === 'signup'

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      onIn(await (signup ? api.signup : api.login)(email, password))
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  return (
    <main className="narrow">
      <h1>Twiggy Genie</h1>
      <p>Tell Genie what you feel like eating. It finds it, and asks before ordering.</p>
      <form onSubmit={submit} className="form">
        <h2>{signup ? 'Create an account' : 'Log in'}</h2>
        <label>
          Email
          <input type="email" autoComplete="email" required maxLength={254} value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          Password{signup && ' (8 characters or more)'}
          <input
            type="password"
            autoComplete={signup ? 'new-password' : 'current-password'}
            required
            minLength={8}
            maxLength={128}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {error && (
          <p className="bad" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="button primary" disabled={busy}>
          {signup ? 'Create account' : 'Log in'}
        </button>
      </form>
      <button
        type="button"
        className="link"
        onClick={() => {
          setMode(signup ? 'login' : 'signup')
          setError('')
        }}
      >
        {signup ? 'I already have an account' : 'Create an account'}
      </button>
    </main>
  )
}
