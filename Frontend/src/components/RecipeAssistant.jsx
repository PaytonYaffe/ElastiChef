import { useEffect, useRef, useState } from 'react'
import { askQuestion } from '../api.js'


// const MOCK_RECIPES = [
//   { name: 'Greek Yogurt Berry Bowl', calories: 280, protein: 22, tags: ['breakfast', 'quick', 'high-protein'] },
//   { name: 'Veggie Scramble with Toast', calories: 340, protein: 20, tags: ['breakfast', 'vegetarian'] },
//   { name: 'Peanut Butter Banana Smoothie', calories: 410, protein: 25, tags: ['breakfast', 'quick', 'sweet'] },
//   { name: 'Grilled Chicken Salad', calories: 450, protein: 40, tags: ['lunch', 'high-protein', 'low-carb'] },
//   { name: 'Lentil & Veggie Soup', calories: 320, protein: 18, tags: ['lunch', 'vegetarian', 'comfort'] },
//   { name: 'Salmon with Roasted Veggies', calories: 520, protein: 38, tags: ['dinner', 'high-protein'] },
//   { name: 'Tofu Stir Fry', calories: 400, protein: 24, tags: ['dinner', 'vegetarian', 'quick'] },
// ]

// Placeholder for the real RAG-backed suggestion endpoint.
// function getMockSuggestions(query) {
//   const q = query.toLowerCase()
//   let results = MOCK_RECIPES

//   if (q.includes('breakfast') || q.includes('oatmeal') || q.includes('morning')) {
//     results = MOCK_RECIPES.filter((r) => r.tags.includes('breakfast'))
//   } else if (q.includes('lunch')) {
//     results = MOCK_RECIPES.filter((r) => r.tags.includes('lunch'))
//   } else if (q.includes('dinner')) {
//     results = MOCK_RECIPES.filter((r) => r.tags.includes('dinner'))
//   }

//   if (q.includes('protein') || q.includes('high-protein') || q.includes('muscle')) {
//     results = results.filter((r) => r.protein >= 20)
//   }
//   if (q.includes('quick') || q.includes('fast') || q.includes('easy')) {
//     results = results.filter((r) => r.tags.includes('quick'))
//   }
//   if (q.includes('vegetarian') || q.includes('veggie') || q.includes('no meat')) {
//     results = results.filter((r) => r.tags.includes('vegetarian'))
//   }

//   return results.length ? results : MOCK_RECIPES.slice(0, 3)
// }


// Some dataset links have no scheme ("www.example.com/..."); without one the
// browser treats them as paths on our own site.
function toHref(link) {
  return /^https?:\/\//i.test(link) ? link : `https://${link}`
}

const SOURCE_LABELS = { recipe: 'Recipe', usda: 'USDA' }


export default function RecipeAssistant() {
  const [query, setQuery] = useState('')
  const [history, setHistory] = useState([
    {
      role: 'assistant',
      text: 'Hi! Tell me what you don\'t want to eat, or what goal you\'re targeting, and I\'ll suggest alternatives.',
    },
  ])
  const [loading, setLoading] = useState(false)
  const endRef = useRef(null)

  // Keep the newest message in view.
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [history, loading])

  async function handleSubmit(e) {
    e.preventDefault()
    const text = query.trim()
    if (!text || loading) return

    // Show the user's message straight away, before the slow request.
  setHistory((h) => [...h, { role: 'user', text }])
  setQuery('')
  setLoading(true)

  try {
    const { answer, sources } = await askQuestion(text)
    setHistory((h) => [...h, { role: 'assistant', text: answer, sources }])
  } catch (err) {
    setHistory((h) => [...h, { role: 'assistant', text: err.message, error: true }])
  } finally {
    setLoading(false)   // runs on success and on failure
  
  }
}

  return (
    <section className="card recipe-assistant-card">
      <h2>Recipe Assistant</h2>
      <p className="hint">
        Example: "My plan has oatmeal for breakfast, but I don't want that today. What are my options?"
      </p>

      <div className="chat-log">
        {history.map((msg, i) => (
          <div key={i} className={`chat-msg ${msg.role}`}>
            <p className={msg.error ? 'error' : undefined}>{msg.text}</p>

            {msg.sources?.length > 0 && (
              <ol className="source-list">
                {msg.sources.map((s) => (
                  <li key={`${s.source}-${s.id}`} className="source-item">
                    <span className="source-n">[{s.n}]</span>
                    {s.link ? (
                      <a href={toHref(s.link)} target="_blank" rel="noopener noreferrer">
                        {s.title}
                      </a>
                    ) : (
                      <span>{s.title}</span>
                    )}
                    <span className={`source-tag ${s.source}`}>
                      {SOURCE_LABELS[s.source] ?? s.source}
                    </span>
                  </li>
                ))}
              </ol>
            )}
          </div>
        ))}

        {loading && (
          <div className="chat-msg assistant">
            <p className="thinking">Thinking…</p>
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form className="chat-form" onSubmit={handleSubmit}>
        <input
          type="text"
          placeholder="What do you want to eat instead?"
          value={query}
          maxLength={2000}
          disabled={loading}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button type="submit" disabled={loading || !query.trim()}>
          {loading ? 'Asking…' : 'Ask'}
        </button>
      </form>
    </section>
  )
}
