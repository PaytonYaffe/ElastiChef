import { useState } from 'react'

const DEFAULT_GOALS = { calories: 2000, protein: 120 }

export default function GoalTracker({ loggedMeals = [], error, onAddMeal, onRemoveMeal, onResetMeals }) {
  const [goals, setGoals] = useState(DEFAULT_GOALS)
  const [entry, setEntry] = useState({ name: '', calories: '', protein: '' })
  const [formError, setFormError] = useState(null)
  const [saving, setSaving] = useState(false)

  // Every meal, from chat or the form below, is saved, so totals come from the log alone.
  const consumed = loggedMeals.reduce(
    (totals, meal) => ({
      calories: totals.calories + (Number(meal.calories) || 0),
      protein: totals.protein + (Number(meal.protein) || 0),
    }),
    { calories: 0, protein: 0 },
  )

  async function addEntry(e) {
    e.preventDefault()
    const name = entry.name.trim()
    const cal = Math.round(Number(entry.calories) || 0)
    const prot = Math.round(Number(entry.protein) || 0)
    if (!name) return setFormError('Give the meal a name.')
    if (cal === 0 && prot === 0) return setFormError('Enter calories, protein, or both.')

    setSaving(true)
    setFormError(null)
    try {
      await onAddMeal?.({ name, calories: cal, protein: prot })
      setEntry({ name: '', calories: '', protein: '' })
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
          <span>{consumed.protein}g / {goals.protein}g</span>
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
        <input
          type="number"
          min="0"
          placeholder="Protein (g)"
          value={entry.protein}
          onChange={(e) => setEntry((en) => ({ ...en, protein: e.target.value }))}
        />
        <div className="entry-actions">
          <button type="submit" disabled={saving}>{saving ? 'Logging…' : 'Log meal'}</button>
          <button type="button" className="secondary" onClick={resetDay}>Reset day</button>
        </div>
        {formError && <p className="form-error" role="alert">{formError}</p>}
      </form>

      {error && <p className="form-error" role="alert">{error}</p>}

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
