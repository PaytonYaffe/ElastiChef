import { useState } from 'react'
import GoalTracker from './components/GoalTracker.jsx'
import RecipeAssistant from './components/RecipeAssistant.jsx'
import './App.css'

export default function App() {
  return (
    <div className="app">
      <header className="app-header">
        <h1>ElastiChef</h1>
        <p>Recipes that fit your goals — ask, track, eat.</p>
      </header>

      <main className="app-main">
        <GoalTracker />
        <RecipeAssistant />
      </main>

      <footer className="app-footer">
        <p>Answers come from our recipe collection and USDA nutrition data, written by Gemini.</p>
      </footer>
    </div>
  )
}
