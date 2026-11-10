import { useState } from 'react'

export default function RecipeCard({ recipe, onLog }) {
  const [status, setStatus] = useState('idle')

  async function handleLog() {
    if (status !== 'idle') return
    setStatus('logging')

    try {
      await onLog(recipe)
      setStatus('logged')
    } catch {
      setStatus('idle')
    }
  }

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

      <div className="recipe-nutrition" aria-label="Recipe nutrition">
        <span><strong>{recipe.calories}</strong> calories</span>
        <span><strong>{recipe.protein}g</strong> protein</span>
      </div>

      <button type="button" onClick={handleLog} disabled={status !== 'idle'}>
        {status === 'logging' ? 'Adding…' : status === 'logged' ? 'Added to log ✓' : 'Add to log'}
      </button>
    </article>
  )
}
