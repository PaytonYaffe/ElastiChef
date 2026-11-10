import { useState } from 'react'

const DEFAULT_GOALS = { calories: 2000, protein: 120 }

export default function GoalTracker({ loggedMeals = [], onRemoveMeal, onResetMeals }) {
  const [goals, setGoals] = useState(DEFAULT_GOALS)
  const [manualConsumed, setManualConsumed] = useState({ calories: 0, protein: 0 })
  const [entry, setEntry] = useState({ calories: '', protein: '' })

  const consumed = loggedMeals.reduce(
    (totals, meal) => ({
      calories: totals.calories + (Number(meal.calories) || 0),
      protein: totals.protein + (Number(meal.protein) || 0),
    }),
    manualConsumed,
  )

  function addEntry(e) {
    e.preventDefault()
    const cal = Number(entry.calories) || 0
    const prot = Number(entry.protein) || 0
    if (cal === 0 && prot === 0) return
    setManualConsumed((c) => ({ calories: c.calories + cal, protein: c.protein + prot }))
    setEntry({ calories: '', protein: '' })
  }

  function resetDay() {
    setManualConsumed({ calories: 0, protein: 0 })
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
          <button type="submit">Log meal</button>
          <button type="button" className="secondary" onClick={resetDay}>Reset day</button>
        </div>
      </form>

      <div className="meal-log" aria-live="polite">
        <div className="meal-log-head">
          <h3>Today's recipe log</h3>
          <span className="muted">{loggedMeals.length} logged</span>
        </div>

        {loggedMeals.length === 0 ? (
          <p className="muted">Recipes added from the chat will appear here.</p>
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
