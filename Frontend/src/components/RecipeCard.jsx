import { useState } from 'react'
import { MEAL_TYPES, toMealType } from '../mealTypes.js'

export default function RecipeCard({ recipe, onLog }) {
  const [status, setStatus] = useState('idle')
  const [error, setError] = useState(null)
  const [mealType, setMealType] = useState(() => toMealType(recipe.category))
  const [date, setDate] = useState('')
  const [nutrition, setNutrition] = useState({
    calories: String(recipe.calories ?? ''),
    protein: String(recipe.protein ?? ''),
    carbs: String(recipe.carbs ?? ''),
    fat: String(recipe.fat ?? ''),
  })

  function startLogging() {
    setNutrition({
      calories: String(recipe.calories ?? ''),
      protein: String(recipe.protein ?? ''),
      carbs: String(recipe.carbs ?? ''),
      fat: String(recipe.fat ?? ''),
    })
    setMealType(toMealType(recipe.category))
    setDate('')
    setError(null)
    setStatus('editing')
  }

  function cancelLogging() {
    setStatus('idle')
  }

  async function confirmLog(event) {
    event.preventDefault()
    const calories = Number(nutrition.calories)
    const protein = Number(nutrition.protein)

    if (!Number.isFinite(calories) || calories < 0 || !Number.isFinite(protein) || protein < 0) return

    setStatus('logging')
    setError(null)
    try {
      await onLog({ ...recipe, calories, protein, carbs: nutrition.carbs, fat: nutrition.fat, mealType, date })
      setStatus('logged')
    } catch (err) {
      setError(err?.message || "Couldn't add this meal. Try again.")
      setStatus('editing')
    }
  }

  const nutritionIsValid =
    nutrition.calories !== '' &&
    nutrition.protein !== '' &&
    Number(nutrition.calories) >= 0 &&
    Number(nutrition.protein) >= 0

  return (
    <article className="chat-recipe-card">
      <div className="recipe-card-head">
        <div>
          {recipe.category && <span className="recipe-category">{recipe.category}</span>}
          <h3>{recipe.title}</h3>
        </div>
        {recipe.servings && <span className="recipe-servings">{recipe.servings} serving</span>}
      </div>

      {recipe.description && <p className="recipe-description">{recipe.description}</p>}

      {status === 'editing' || status === 'logging' ? (
        <form className="recipe-log-form" onSubmit={confirmLog}>
          <p>Confirm nutrition before adding this meal:</p>
          <p>Chart values are stored in this browser tab. Protein in the saved meal log is rounded to a whole gram.</p>
          <div className="recipe-log-fields">
            <label>
              Calories
              <input
                type="number"
                min="0"
                step="1"
                required
                value={nutrition.calories}
                disabled={status === 'logging'}
                onChange={(event) => setNutrition((current) => ({ ...current, calories: event.target.value }))}
              />
            </label>
            <label>
              Protein (g)
              <input
                type="number"
                min="0"
                step="any"
                required
                value={nutrition.protein}
                disabled={status === 'logging'}
                onChange={(event) => setNutrition((current) => ({ ...current, protein: event.target.value }))}
              />
            </label>
            <label>
              Carbs (g, optional)
              <input
                type="number" min="0" step="any" value={nutrition.carbs}
                disabled={status === 'logging'}
                onChange={(event) => setNutrition((current) => ({ ...current, carbs: event.target.value }))}
              />
            </label>
            <label>
              Fat (g, optional)
              <input
                type="number" min="0" step="any" value={nutrition.fat}
                disabled={status === 'logging'}
                onChange={(event) => setNutrition((current) => ({ ...current, fat: event.target.value }))}
              />
            </label>
            <label>
              Meal type
              <select value={mealType} disabled={status === 'logging'} onChange={(event) => setMealType(event.target.value)}>
                {MEAL_TYPES.map((type) => (
                  <option key={type} value={type}>{type[0].toUpperCase() + type.slice(1)}</option>
                ))}
              </select>
            </label>
            <label>
              Date eaten (blank for today)
              <input type="date" value={date} disabled={status === 'logging'} onChange={(event) => setDate(event.target.value)} />
            </label>
          </div>
          <div className="recipe-log-actions">
            <button type="submit" disabled={status === 'logging' || !nutritionIsValid}>
              {status === 'logging' ? 'Adding…' : 'Confirm and add'}
            </button>
            <button type="button" className="secondary" disabled={status === 'logging'} onClick={cancelLogging}>
              Cancel
            </button>
          </div>
          {error && <p className="form-error" role="alert">{error}</p>}
        </form>
      ) : (
        <>
          <div className="recipe-nutrition" aria-label="Recipe nutrition">
            <span><strong>{recipe.calories}</strong> calories</span>
            <span><strong>{recipe.protein}g</strong> protein</span>
          </div>

          <button type="button" onClick={startLogging} disabled={status === 'logged'}>
            {status === 'logged' ? (date ? `Added for ${date} ✓` : 'Added to log ✓') : 'Add to log'}
          </button>
        </>
      )}
    </article>
  )
}
