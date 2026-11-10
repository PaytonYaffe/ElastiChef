import { useEffect, useRef, useState } from 'react'
import { askQuestion } from '../api.js'
import RecipeCard from './RecipeCard.jsx'
import { TEST_RECIPE_RESPONSE } from '../testRecipeData.js'

// Some dataset links have no scheme ("www.example.com/..."); without one the
// browser treats them as paths on our own site.
function toHref(link) {
  return /^https?:\/\//i.test(link) ? link : `https://${link}`
}

const SOURCE_LABELS = { recipe: 'Recipe', usda: 'USDA' }


export default function RecipeAssistant({ onLog }) {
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

    setQuery('')

    // Frontend-only demo: inject the expected backend JSON without making a request.
    if (text === '/test-add-meal') {
      const { answer, sources, recipes } = TEST_RECIPE_RESPONSE
      const recipe = recipes[Math.floor(Math.random() * recipes.length)]
      setHistory((h) => [
        ...h,
        { role: 'user', text },
        { role: 'assistant', text: answer, sources, recipes: [recipe] },
      ])
      return
    }

    // Show the user's message straight away, before the slow request.
    setHistory((h) => [...h, { role: 'user', text }])
    setLoading(true)

    try {
      const { answer, sources = [], recipes = [] } = await askQuestion(text)
      setHistory((h) => [...h, { role: 'assistant', text: answer, sources, recipes }])
    } catch (err) {
      setHistory((h) => [...h, { role: 'assistant', text: err.message, error: true }])
    } finally {
      setLoading(false) // runs on success and on failure
    }
  }

  return (
    <section className="card recipe-assistant-card">
      <h2>Recipe Assistant</h2>
      <p className="hint">
        Example: "My plan has oatmeal for breakfast, but I don't want that today."{' '}
        For the frontend demo, enter <code>/test-add-meal</code>.
      </p>

      <div className="chat-log">
        {history.map((msg, i) => (
          <div key={i} className={`chat-msg ${msg.role}`}>
            <p className={msg.error ? 'error' : undefined}>{msg.text}</p>

            {msg.recipes?.length > 0 && (
              <div className="chat-recipes">
                {msg.recipes.map((recipe) => (
                  <RecipeCard key={recipe.id} recipe={recipe} onLog={onLog} />
                ))}
              </div>
            )}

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
