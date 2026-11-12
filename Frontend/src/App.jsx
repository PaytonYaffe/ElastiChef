import { useEffect, useState } from 'react'
import * as api from './api.js'
import AuthScreen from './components/AuthScreen.jsx'
import GoalTracker from './components/GoalTracker.jsx'
import RecipeAssistant from './components/RecipeAssistant.jsx'
import { guessMealType, toMealType } from './mealTypes.js'
import { clearMacros, readMacros, writeMacros } from './macroStorage.js'
import './App.css'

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
  const [macroError, setMacroError] = useState(null)

  // Load today's meals from the backend whenever someone logs in.
  useEffect(() => {
    if (!user) {
      setLoggedMeals([])
      setToday(null)
      setMacroError(null)
      return
    }
    let cancelled = false
    setMealError(null)
    api
      .getMeals()
      .then((day) => {
        if (cancelled) return
        setToday(day.date)
        let macros = {}
        try {
          macros = readMacros(user.id, day.date)
          setMacroError(null)
        } catch {
          setMacroError('Could not read browser-stored macros. The chart may be incomplete.')
        }
        setLoggedMeals(day.meals.map((meal) => ({ ...fromApi(meal), ...macros[meal.id] })))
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
  async function saveMeal(meal, macros) {
    if (!today) throw new Error("Today's meal log is not loaded. Please refresh and try again.")
    const saved = await api.addMeal(meal)
    const savedMeal = { ...fromApi(saved), ...macros }
    setMealError(null)
    if (saved.date === today) {
      try {
        const values = readMacros(user.id, saved.date)
        values[saved.id] = macros
        writeMacros(user.id, saved.date, values)
        setMacroError(null)
      } catch {
        setMacroError('Meal saved, but macros could not be saved in this browser and will be lost on refresh.')
      }
    }
    if (saved.date === today) {
      setLoggedMeals((meals) => [...meals, savedMeal])
    } else if (!meal.date) {
      try {
        const day = await api.getMeals()
        setToday(day.date)
        let values = {}
        try {
          values = readMacros(user.id, day.date)
          values[saved.id] = macros
          writeMacros(user.id, day.date, values)
          setMacroError(null)
        } catch {
          setMacroError('Meal saved, but macros could not be saved in this browser and will be lost on refresh.')
        }
        setLoggedMeals(day.meals.map((item) => item.id === saved.id ? savedMeal : { ...fromApi(item), ...values[item.id] }))
      } catch (err) {
        setMealError(`Meal saved, but today's log could not be refreshed: ${err.message}`)
      }
    }
    return saved
  }

  // From a chat recipe card. Numbers are whole, as the backend requires.
  async function handleLogRecipe(recipe) {
    const meal = {
      name: recipe.title,
      calories: Math.round(Number(recipe.calories) || 0),
      protein: Math.round(Number(recipe.protein) || 0),
      meal_type: recipe.mealType || toMealType(recipe.category),
      recipe_id: Number.isInteger(recipe.id) ? recipe.id : null,
      date: recipe.date || undefined,
    }
    const macros = {
      chartProtein: Number(recipe.protein),
      carbs: recipe.carbs === '' || recipe.carbs == null ? null : Number(recipe.carbs),
      fat: recipe.fat === '' || recipe.fat == null ? null : Number(recipe.fat),
      macrosComplete: recipe.carbs !== '' && recipe.carbs != null && recipe.fat !== '' && recipe.fat != null,
    }
    try {
      return await saveMeal(meal, macros)
    } catch (err) {
      // Test recipes (and any recipe not in our database) have no matching
      // recipe row: log the meal anyway, just without the link.
      if (err.status === 404 && meal.recipe_id !== null) {
        return await saveMeal({ ...meal, recipe_id: null }, macros)
      } else {
        throw err
      }
    }
  }

  // From the tracker's manual "Log meal" form.
  async function handleAddMeal({ name, calories, protein, carbs, fat, mealType, date }) {
    return saveMeal(
      { name, calories, protein: Math.round(protein ?? 0), meal_type: mealType || guessMealType(), date: date || undefined },
      { chartProtein: protein, carbs, fat, macrosComplete: protein != null && carbs != null && fat != null },
    )
  }

  async function handleRemoveMeal(mealId) {
    try {
      await api.deleteMeal(mealId)
      setMealError(null)
      setLoggedMeals((meals) => meals.filter((meal) => meal.id !== mealId))
      try {
        const values = readMacros(user.id, today)
        delete values[mealId]
        writeMacros(user.id, today, values)
        setMacroError(null)
      } catch {
        setMacroError('Meal deleted, but its browser-stored macros could not be cleared.')
      }
    } catch (err) {
      setMealError(err.message)
    }
  }

  async function handleResetMeals() {
    try {
      await api.clearDay(today)
      setMealError(null)
      setLoggedMeals([])
      try {
        clearMacros(user.id, today)
        setMacroError(null)
      } catch {
        setMacroError('Day reset, but browser-stored macros could not be cleared.')
      }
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
              today={today}
              error={mealError}
              macroError={macroError}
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
