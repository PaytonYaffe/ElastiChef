import { useState } from 'react'
import { guessMealType, MEAL_TYPES } from '../mealTypes.js'

const DEFAULT_GOALS = { calories: 2000, protein: 120 }
const MACROS = [
  { key: 'carbs', label: 'Carbs', color: '#d99a3d', caloriesPerGram: 4 },
  { key: 'protein', label: 'Protein', color: '#4c8a52', caloriesPerGram: 4 },
  { key: 'fat', label: 'Fat', color: '#4d79a8', caloriesPerGram: 9 },
]
const formatNumber = (value) => Number(value.toPrecision(15)).toString()

export default function GoalTracker({ loggedMeals = [], today, error, macroError, onAddMeal, onRemoveMeal, onResetMeals }) {
  const [goals, setGoals] = useState(DEFAULT_GOALS)
  const [entry, setEntry] = useState(() => ({
    name: '', calories: '', protein: '', carbs: '', fat: '', mealType: guessMealType(), date: '',
  }))
  const [formError, setFormError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [saving, setSaving] = useState(false)

  // Every meal, from chat or the form below, is saved, so totals come from the log alone.
  const consumed = loggedMeals.reduce(
    (totals, meal) => ({
      calories: totals.calories + (Number(meal.calories) || 0),
      protein: totals.protein + (Number(meal.protein) || 0),
    }),
    { calories: 0, protein: 0 },
  )
  const completeMeals = loggedMeals.filter((meal) => meal.macrosComplete)
  const incompleteCount = loggedMeals.length - completeMeals.length
  const breakdown = MACROS.map((macro) => {
    const grams = completeMeals.reduce((sum, meal) => sum + (macro.key === 'protein' ? meal.chartProtein ?? meal.protein : meal[macro.key]), 0)
    return { ...macro, grams, calories: grams * macro.caloriesPerGram }
  })
  const macroCalories = breakdown.reduce((sum, macro) => sum + macro.calories, 0)
  let runningCalories = 0
  const slices = breakdown.filter((item) => item.calories > 0).map((item) => {
    const start = (runningCalories / macroCalories) * 100
    runningCalories += item.calories
    return `${item.color} ${start}% ${(runningCalories / macroCalories) * 100}%`
  })

  async function addEntry(e) {
    e.preventDefault()
    const name = entry.name.trim()
    const cal = Math.round(Number(entry.calories) || 0)
    const prot = Number(entry.protein) || 0
    const carbs = entry.carbs === '' ? null : Number(entry.carbs)
    const fat = entry.fat === '' ? null : Number(entry.fat)
    if (!name) return setFormError('Give the meal a name.')
    if (cal === 0 && prot === 0) return setFormError('Enter calories, protein, or both.')

    setSaving(true)
    setFormError(null)
    setNotice(null)
    try {
      const saved = await onAddMeal({
        name, calories: cal, protein: entry.protein === '' ? null : prot,
        carbs, fat, mealType: entry.mealType, date: entry.date,
      })
      if (entry.date && saved.date !== today) {
        setNotice(`Meal saved for ${saved.date}. Today's log only shows today's meals; carbs and fat were not saved.`)
      }
      setEntry({ name: '', calories: '', protein: '', carbs: '', fat: '', mealType: guessMealType(), date: '' })
    } catch (err) {
      setFormError(err.message)
    } finally {
      setSaving(false)
    }
  }

  function resetDay() {
    onResetMeals?.()
  }

  const calPct = Math.min(100, Math.round((consumed.calories / goals.calories) * 100))
  const protPct = Math.min(100, Math.round((consumed.protein / goals.protein) * 100))

  return (
    <section className="card goal-tracker-card">
      <h2>Daily Goal Tracker</h2>

      <div className="goal-row">
        <label>
          Calorie goal
          <input
            type="number"
            min="0"
            value={goals.calories}
            onChange={(e) => setGoals((g) => ({ ...g, calories: Number(e.target.value) || 0 }))}
          />
        </label>
        <label>
          Protein goal (g)
          <input
            type="number"
            min="0"
            value={goals.protein}
            onChange={(e) => setGoals((g) => ({ ...g, protein: Number(e.target.value) || 0 }))}
          />
        </label>
      </div>

      <div className="progress-block">
        <div className="progress-label">
          <span>Calories</span>
          <span>{consumed.calories} / {goals.calories}</span>
        </div>
        <div className="progress-bar">
          <div className="progress-fill calories" style={{ width: `${calPct}%` }} />
        </div>

        <div className="progress-label">
          <span>Protein</span>
          <span>{formatNumber(consumed.protein)}g / {goals.protein}g</span>
        </div>
        <div className="progress-bar">
          <div className="progress-fill protein" style={{ width: `${protPct}%` }} />
        </div>
      </div>

      <form className="entry-form" onSubmit={addEntry}>
        <input
          type="text"
          placeholder="What did you eat?"
          aria-label="Meal name"
          maxLength={512}
          value={entry.name}
          onChange={(e) => setEntry((en) => ({ ...en, name: e.target.value }))}
        />
        <input
          type="number"
          min="0"
          placeholder="Calories eaten"
          value={entry.calories}
          onChange={(e) => setEntry((en) => ({ ...en, calories: e.target.value }))}
        />
        <div className="entry-macros">
          <input
            type="number"
            min="0"
            step="any"
            placeholder="Protein (g)"
            aria-label="Protein (g)"
            value={entry.protein}
            onChange={(e) => setEntry((en) => ({ ...en, protein: e.target.value }))}
          />
          <input
            type="number" min="0" step="any" placeholder="Carbs (g)" aria-label="Carbs (g)"
            value={entry.carbs}
            onChange={(e) => setEntry((en) => ({ ...en, carbs: e.target.value }))}
          />
          <input
            type="number" min="0" step="any" placeholder="Fat (g)" aria-label="Fat (g)"
            value={entry.fat}
            onChange={(e) => setEntry((en) => ({ ...en, fat: e.target.value }))}
          />
        </div>
        <label className="meal-field">
          Meal type
          <select value={entry.mealType} onChange={(e) => setEntry((en) => ({ ...en, mealType: e.target.value }))}>
            {MEAL_TYPES.map((type) => (
              <option key={type} value={type}>{type[0].toUpperCase() + type.slice(1)}</option>
            ))}
          </select>
        </label>
        <label className="meal-field">
          Date eaten (blank for today)
          <input
            type="date"
            max={today || undefined}
            value={entry.date}
            onChange={(e) => setEntry((en) => ({ ...en, date: e.target.value }))}
          />
        </label>
        <div className="entry-actions">
          <button type="submit" disabled={saving || !today}>{saving ? 'Logging…' : 'Log meal'}</button>
          <button type="button" className="secondary" disabled={!today} onClick={resetDay}>Reset day</button>
        </div>
        {formError && <p className="form-error" role="alert">{formError}</p>}
        {notice && <p className="meal-notice" role="status">{notice}</p>}
      </form>

      {error && <p className="form-error" role="alert">{error}</p>}

      <section className="meal-breakdown" aria-labelledby="breakdown-heading">
        <h3 id="breakdown-heading">Today's macronutrient breakdown</h3>
        <p className="muted">Chart values are stored in this browser tab. Protein in the saved meal log is rounded to a whole gram.</p>
        {macroError && <p className="form-error" role="alert">{macroError}</p>}
        {macroCalories === 0 ? (
          <p className="muted">Log a meal with protein, carbs, and fat to see your breakdown. Enter 0 when a macro is absent.</p>
        ) : (
          <div className="meal-breakdown-content">
            <div className="meal-pie" aria-hidden="true" style={{ background: `conic-gradient(${slices.join(', ')})` }} />
            <ul className="meal-breakdown-legend">
              {breakdown.map(({ key, label, grams, calories, color }) => (
                <li key={key}>
                  <span className="meal-swatch" style={{ backgroundColor: color }} />
                  <span>{label}: {formatNumber(grams)}g · {formatNumber(calories)} cal ({Math.round(calories / macroCalories * 100)}%)</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {macroCalories > 0 && <p className="muted">Percentages use calories from macros: 4 cal/g for carbs and protein, 9 cal/g for fat.</p>}
        {incompleteCount > 0 && <p className="muted">{incompleteCount} {incompleteCount === 1 ? 'meal is' : 'meals are'} excluded because macro values are incomplete.</p>}
      </section>

      <div className="meal-log" aria-live="polite">
        <div className="meal-log-head">
          <h3>Today's recipe log</h3>
          <span className="muted">{loggedMeals.length} logged</span>
        </div>

        {loggedMeals.length === 0 ? (
          <p className="muted">Meals you log, here or from the chat, will appear here.</p>
        ) : (
          <ul className="meal-list">
            {loggedMeals.map((meal) => (
              <li className="meal-item" key={meal.id}>
                <span className="meal-name">
                  <strong>{meal.name}</strong>
                  <small>{meal.mealType}</small>
                </span>
                <span className="meal-nums">{meal.calories} cal · {meal.protein}g</span>
                <button
                  type="button"
                  className="icon-btn danger"
                  aria-label={`Remove ${meal.name} from log`}
                  onClick={() => onRemoveMeal?.(meal.id)}
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}
