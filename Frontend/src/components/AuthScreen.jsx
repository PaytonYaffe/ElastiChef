import { useState } from 'react'
import { login, loginAsGuest, register } from '../api.js'

// Log in or create an account. The backend sets the session cookie; we just
// hand the returned user up to App.
export default function AuthScreen({ onAuthed }) {
  const [mode, setMode] = useState('login') // 'login' | 'register'
  const [form, setForm] = useState({ username: '', email: '', password: '' })
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const set = (field) => (e) => setForm((f) => ({ ...f, [field]: e.target.value }))

  async function handleSubmit(e) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const user =
        mode === 'login'
          ? await login(form.username, form.password)
          : await register(form.username, form.email, form.password)
      onAuthed(user)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function handleGuest() {
    setBusy(true)
    setError(null)
    try {
      onAuthed(await loginAsGuest())
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  function switchMode(next) {
    setMode(next)
    setError(null)
  }

  return (
    <section className="card auth-card">
      <div className="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'login'}
          className={mode === 'login' ? 'tab active' : 'tab'}
          onClick={() => switchMode('login')}
        >
          Log in
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'register'}
          className={mode === 'register' ? 'tab active' : 'tab'}
          onClick={() => switchMode('register')}
        >
          Create account
        </button>
      </div>

      <form className="auth-form" onSubmit={handleSubmit}>
        <label>
          Username
          <input type="text" autoComplete="username" required value={form.username} onChange={set('username')} />
        </label>
        {mode === 'register' && (
          <label>
            Email
            <input type="email" autoComplete="email" required value={form.email} onChange={set('email')} />
          </label>
        )}
        <label>
          Password
          <input
            type="password"
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            required
            minLength={mode === 'register' ? 8 : undefined}
            value={form.password}
            onChange={set('password')}
          />
        </label>
        {mode === 'register' && <p className="hint">At least 8 characters.</p>}
        {error && <p className="form-error" role="alert">{error}</p>}
        <button type="submit" disabled={busy}>
          {busy ? 'One moment…' : mode === 'login' ? 'Log in' : 'Create account'}
        </button>
      </form>

      <div className="guest-option">
        <span className="divider">or</span>
        <button type="button" className="secondary" onClick={handleGuest} disabled={busy}>
          Continue as guest
        </button>
        <p className="hint">No sign-up. Your meals stay on this browser until you log out.</p>
      </div>
    </section>
  )
}
