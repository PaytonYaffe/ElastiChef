import { useEffect, useState } from 'react'
import * as api from './api.js'
import AuthScreen from './components/AuthScreen.jsx'
import GoalTracker from './components/GoalTracker.jsx'
import RecipeAssistant from './components/RecipeAssistant.jsx'
import './App.css'

// The backend only accepts these meal types (lowercase).
const MEAL_TYPES = ['breakfast', 'lunch', 'dinner', 'snack']

// A sensible meal type for meals logged without one, by time of day.
function guessMealType() {
  const h = new Date().getHours()
  if (h < 11) return 'breakfast'
  if (h < 15) return 'lunch'
  if (h >= 17 && h < 22) return 'dinner'
  return 'snack'
}

// A recipe card's category ("Dinner") as a backend meal type ("dinner").
function toMealType(category) {
  const type = String(category ?? '').toLowerCase()
  return MEAL_TYPES.includes(type) ? type : guessMealType()
}

const capitalize = (s) => s.charAt(0).toUpperCase() + s.slice(1)

// A meal from /api/meals in the shape the tracker displays.
function fromApi(meal) {
  return {
    id: meal.id,
    recipeId: meal.recipe_id,
    name: meal.name,
    calories: meal.calories,
    protein: meal.protein,
    mealType: capitalize(meal.meal_type),
    date: meal.date,
    loggedAt: meal.logged_at,
  }
}

export default function App() {
  // undefined: still checking the session cookie; null: logged out.
  const [user, setUser] = useState(undefined)
  const [bootError, setBootError] = useState(null)
  const [loggedMeals, setLoggedMeals] = useState([])
  const [today, setToday] = useState(null) // the server's date, for "Reset day"
  const [mealError, setMealError] = useState(null)

  // Load today's meals from the backend whenever someone logs in.
  useEffect(() => {
    if (!user) {
      setLoggedMeals([])
      return
    }
    let cancelled = false
    setMealError(null)
    api
      .getMeals()
      .then((day) => {
        if (cancelled) return
        setToday(day.date)
        setLoggedMeals(day.meals.map(fromApi))
      })
      .catch((err) => !cancelled && setMealError(err.message))
    return () => {
      cancelled = true
    }
  }, [user?.id])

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
      setUser(null) // the effect above clears the log
    }
  }

  // Saves a meal and adds the saved row (with its id and date) to the log.
  // Throws on failure so the caller can show the error.
  async function saveMeal(meal) {
    const saved = await api.addMeal(meal)
    setMealError(null)
    setLoggedMeals((meals) => [...meals, fromApi(saved)])
  }

  // From a chat recipe card. Numbers are whole, as the backend requires.
  async function handleLogRecipe(recipe) {
    const meal = {
      name: recipe.title,
      calories: Math.round(Number(recipe.calories) || 0),
      protein: Math.round(Number(recipe.protein) || 0),
      meal_type: toMealType(recipe.category),
      recipe_id: Number.isInteger(recipe.id) ? recipe.id : null,
    }
    try {
      await saveMeal(meal)
    } catch (err) {
      // Test recipes (and any recipe not in our database) have no matching
      // recipe row: log the meal anyway, just without the link.
      if (err.status === 404 && meal.recipe_id !== null) {
        await saveMeal({ ...meal, recipe_id: null })
      } else {
        throw err
      }
    }
  }

  // From the tracker's manual "Log meal" form.
  async function handleAddMeal({ name, calories, protein }) {
    await saveMeal({ name, calories, protein, meal_type: guessMealType() })
  }

  async function handleRemoveMeal(mealId) {
    try {
      await api.deleteMeal(mealId)
      setMealError(null)
      setLoggedMeals((meals) => meals.filter((meal) => meal.id !== mealId))
    } catch (err) {
      setMealError(err.message)
    }
  }

  async function handleResetMeals() {
    try {
      await api.clearDay(today)
      setMealError(null)
      setLoggedMeals([])
    } catch (err) {
      setMealError(err.message)
    }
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
              error={mealError}
              onAddMeal={handleAddMeal}
              onRemoveMeal={handleRemoveMeal}
              onResetMeals={handleResetMeals}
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
