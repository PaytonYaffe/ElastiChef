import { useEffect, useState } from 'react'
import * as api from './api.js'
import AuthScreen from './components/AuthScreen.jsx'
import GoalTracker from './components/GoalTracker.jsx'
import RecipeAssistant from './components/RecipeAssistant.jsx'
import './App.css'

// Login stage: the login screen in front of the original tracker and assistant.
// Replaced by the full App.jsx once hooks.js and the new components are in.
export default function App() {
  // undefined: still checking the session cookie; null: logged out.
  const [user, setUser] = useState(undefined)
  const [bootError, setBootError] = useState(null)

  useEffect(() => {
    api.onUnauthorized(() => setUser(null)) // session expired mid-use
    api.getCurrentUser().then(setUser).catch((err) => {
      setBootError(err.message)
      setUser(null)
    })
  }, [])

  const guest = api.isGuest(user)
  // A guest can't log back in, so their logout takes a second click.
  const [confirmingLogout, setConfirmingLogout] = useState(false)
  useEffect(() => {
    if (!confirmingLogout) return
    const t = setTimeout(() => setConfirmingLogout(false), 4000)
    return () => clearTimeout(t)
  }, [confirmingLogout])

  async function handleLogout() {
    if (guest && !confirmingLogout) return setConfirmingLogout(true)
    setConfirmingLogout(false)
    try {
      await api.logout()
    } finally {
      setUser(null)
    }
  }

  return (
    <div className={`app${user ? ' authenticated-app' : ''}`}>
      {import.meta.env.VITE_MOCK === 'true' && (
        <p className="mock-banner">
          Demo mode: fake data in your browser, no backend. Any username and password work.
        </p>
      )}
      <header className="app-header">
        <h1>ElastiChef</h1>
        <p>Recipes that fit your goals — ask, track, eat.</p>
        {user && (
          <p className="user-bar">
            {guest ? (
              <span className="guest-badge">Guest</span>
            ) : (
              <>
                Signed in as <strong>{user.username}</strong>
              </>
            )}
            <button type="button" className="link-btn" onClick={handleLogout}>
              {!guest ? 'Log out' : confirmingLogout ? 'Click again: your guest data will be gone' : 'End guest session'}
            </button>
          </p>
        )}
      </header>

      <main className={`app-main${user ? ' authenticated-layout' : ''}`}>
        {user === undefined && <p className="muted center">Loading…</p>}
        {user === null && (
          <>
            {bootError && <p className="form-error center">{bootError}</p>}
            <AuthScreen
              onAuthed={(u) => {
                setBootError(null)
                setUser(u)
              }}
            />
          </>
        )}
        {user && (
          <>
            <GoalTracker />
            {/* View/Log do nothing until the recipe view is wired in. */}
            <RecipeAssistant remaining={null} onView={() => {}} onLog={() => {}} />
          </>
        )}
      </main>

      <footer className="app-footer">
        <p>Answers come from our recipe collection and USDA nutrition data, written by Gemini.</p>
      </footer>
    </div>
  )
}
