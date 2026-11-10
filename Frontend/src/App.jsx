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
  const [loggedMeals, setLoggedMeals] = useState([])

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
      setLoggedMeals([])
      setUser(null)
    }
  }

  function handleLogRecipe(recipe) {
    setLoggedMeals((meals) => [
      ...meals,
      {
        id: crypto.randomUUID(),
        recipeId: recipe.id,
        name: recipe.title,
        calories: Number(recipe.calories) || 0,
        protein: Number(recipe.protein) || 0,
        mealType: recipe.category || 'Meal',
        loggedAt: new Date().toISOString(),
      },
    ])
  }

  function handleRemoveMeal(mealId) {
    setLoggedMeals((meals) => meals.filter((meal) => meal.id !== mealId))
  }

  return (
    <div className={`app${user ? ' authenticated-app' : ''}`}>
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
            <GoalTracker
              loggedMeals={loggedMeals}
              onRemoveMeal={handleRemoveMeal}
              onResetMeals={() => setLoggedMeals([])}
            />
            <RecipeAssistant onLog={handleLogRecipe} />
          </>
        )}
      </main>

      <footer className="app-footer">
        <p>Answers come from our recipe collection and USDA nutrition data, written by Gemini.</p>
      </footer>
    </div>
  )
}
