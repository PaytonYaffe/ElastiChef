import { useState } from 'react'

const MOCK_RECIPES = [
  { name: 'Greek Yogurt Berry Bowl', calories: 280, protein: 22, tags: ['breakfast', 'quick', 'high-protein'] },
  { name: 'Veggie Scramble with Toast', calories: 340, protein: 20, tags: ['breakfast', 'vegetarian'] },
  { name: 'Peanut Butter Banana Smoothie', calories: 410, protein: 25, tags: ['breakfast', 'quick', 'sweet'] },
  { name: 'Grilled Chicken Salad', calories: 450, protein: 40, tags: ['lunch', 'high-protein', 'low-carb'] },
  { name: 'Lentil & Veggie Soup', calories: 320, protein: 18, tags: ['lunch', 'vegetarian', 'comfort'] },
  { name: 'Salmon with Roasted Veggies', calories: 520, protein: 38, tags: ['dinner', 'high-protein'] },
  { name: 'Tofu Stir Fry', calories: 400, protein: 24, tags: ['dinner', 'vegetarian', 'quick'] },
]

// Placeholder for the real RAG-backed suggestion endpoint.
function getMockSuggestions(query) {
  const q = query.toLowerCase()
  let results = MOCK_RECIPES

  if (q.includes('breakfast') || q.includes('oatmeal') || q.includes('morning')) {
    results = MOCK_RECIPES.filter((r) => r.tags.includes('breakfast'))
  } else if (q.includes('lunch')) {
    results = MOCK_RECIPES.filter((r) => r.tags.includes('lunch'))
  } else if (q.includes('dinner')) {
    results = MOCK_RECIPES.filter((r) => r.tags.includes('dinner'))
  }

  if (q.includes('protein') || q.includes('high-protein') || q.includes('muscle')) {
    results = results.filter((r) => r.protein >= 20)
  }
  if (q.includes('quick') || q.includes('fast') || q.includes('easy')) {
    results = results.filter((r) => r.tags.includes('quick'))
  }
  if (q.includes('vegetarian') || q.includes('veggie') || q.includes('no meat')) {
    results = results.filter((r) => r.tags.includes('vegetarian'))
  }

  return results.length ? results : MOCK_RECIPES.slice(0, 3)
}

export default function RecipeAssistant() {
  const [query, setQuery] = useState('')
  const [history, setHistory] = useState([
    {
      role: 'assistant',
      text: 'Hi! Tell me what you don\'t want to eat, or what goal you\'re targeting, and I\'ll suggest alternatives.',
    },
  ])

  function handleSubmit(e) {
    e.preventDefault()
    const text = query.trim()
    if (!text) return

    const suggestions = getMockSuggestions(text)
    setHistory((h) => [
      ...h,
      { role: 'user', text },
      { role: 'assistant', text: 'Here are a few options that could work:', suggestions },
    ])
    setQuery('')
  }

  return (
    <section className="card">
      <h2>Recipe Assistant</h2>
      <p className="hint">
        Example: "My plan has oatmeal for breakfast, but I don't want that today. What are my options?"
      </p>

      <div className="chat-log">
        {history.map((msg, i) => (
          <div key={i} className={`chat-msg ${msg.role}`}>
            <p>{msg.text}</p>
            {msg.suggestions && (
              <ul className="recipe-list">
                {msg.suggestions.map((r) => (
                  <li key={r.name} className="recipe-item">
                    <strong>{r.name}</strong>
                    <span>{r.calories} cal · {r.protein}g protein</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
      </div>

      <form className="chat-form" onSubmit={handleSubmit}>
        <input
          type="text"
          placeholder="What do you want to eat instead?"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button type="submit">Ask</button>
      </form>
    </section>
  )
}
