import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'
import { ApiError, api, setOnLoggedOut } from './api'
import { ChatPage } from './chat/ChatPage'
import { useChat } from './chat/useChat'
import { GroupOrder } from './pages/GroupOrder'
import { Login } from './pages/Login'
import { McpToken } from './pages/McpToken'
import { Orders } from './pages/Orders'
import { ProfileForm } from './pages/ProfileForm'
import type { Profile } from './types'
import { useGroup } from './useGroup'

// Hash routes, so the server only ever has to serve index.html at "/".
const subscribe = (change: () => void) => {
  window.addEventListener('hashchange', change)
  return () => window.removeEventListener('hashchange', change)
}
const usePath = () => useSyncExternalStore(subscribe, () => location.hash.slice(1) || '/')

export function App() {
  const path = usePath()
  // A friend with a shared link needs no account, so no profile is asked for.
  if (path.startsWith('/g/')) return <GroupOrder key={path} token={path.slice(3)} />
  return <Account />
}

function Account() {
  // undefined while we find out, null when logged out.
  const [profile, setProfile] = useState<Profile | null | undefined>(undefined)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setError('')
    api.profile().then(setProfile, (e: ApiError) => {
      if (e.status === 401) setProfile(null)
      else setError(e.message)
    })
  }, [])

  useEffect(() => {
    setOnLoggedOut(() => setProfile(null))
    load()
  }, [load])

  if (error)
    return (
      <main className="narrow">
        <h1>Twiggy Genie</h1>
        <p className="bad" role="alert">
          {error}
        </p>
        <button type="button" className="button" onClick={load}>
          Try again
        </button>
      </main>
    )
  if (profile === undefined) return null
  if (profile === null)
    return (
      <Login
        onIn={(p) => {
          location.hash = '/'
          setProfile(p)
        }}
      />
    )
  if (!profile.city || !profile.address)
    return (
      <main className="narrow">
        <h1>Before your first order</h1>
        <p>Genie uses this to leave out what you can't eat and to know where to deliver.</p>
        <ProfileForm profile={profile} first onSaved={setProfile} />
      </main>
    )
  return <Shell profile={profile} onProfile={setProfile} />
}

function Shell({ profile, onProfile }: { profile: Profile; onProfile: (p: Profile | null) => void }) {
  const path = usePath()
  // Lives here, so a turn carries on while another page is open.
  const chat = useChat()
  const group = useGroup(chat.state.cart, chat.refreshCart)
  const [error, setError] = useState('')
  const link = (to: string, label: string) => (
    <a href={`#${to}`} aria-current={path === to ? 'page' : undefined}>
      {label}
    </a>
  )

  return (
    <div className={path === '/' ? 'app app-chat' : 'app'}>
      <a className="skip" href={`#${path}`} onClick={(e) => (e.preventDefault(), document.getElementById('main')?.focus())}>
        Skip to content
      </a>
      <header>
        <a href="#/" className="name">
          Twiggy Genie
        </a>
        <nav aria-label="Pages">
          {link('/', 'Chat')}
          {link('/orders', 'Orders')}
          {link('/profile', 'Profile')}
        </nav>
      </header>
      <div id="main" tabIndex={-1}>
        {path === '/orders' ? (
          <Orders />
        ) : path === '/profile' ? (
          <main className="narrow">
            <h1>Profile</h1>
            <p className="quiet">{profile.email}</p>
            <ProfileForm profile={profile} first={false} onSaved={onProfile} />
            <McpToken />
            <button
              type="button"
              className="button"
              onClick={async () => {
                try {
                  await api.logout()
                  location.hash = '/'
                  onProfile(null)
                } catch (e) {
                  setError((e as Error).message)
                }
              }}
            >
              Log out
            </button>
            {error && (
              <p className="bad" role="alert">
                {error}
              </p>
            )}
          </main>
        ) : (
          <main>
            <ChatPage chat={chat} profile={profile} group={group} />
          </main>
        )}
      </div>
    </div>
  )
}
