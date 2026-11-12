// flask api -every error response from the backend
// { "error": "..." }, so failures throw an errror with that message
// (and the HTTP status on err.status).

let unauthorizedHandler = null

// App registers this so any 401 (an expired session) shows the login screen.
export function onUnauthorized(handler) {
  unauthorizedHandler = handler
}

async function request(path, options = {}) {
  const { quiet401 = false, ...fetchOptions } = options
  let res
  try {
    res = await fetch(path, {
      ...fetchOptions,
      headers: { 'Content-Type': 'application/json', ...fetchOptions.headers },
    })
  } catch (err) {
    // stopped on purpose (e.g. the user kept typing): let the caller ignore it.
    if (err?.name === 'AbortError') throw err
    // fetch only throws when the request never got a response:
    // the backend is down, the proxy is misconfigured, or the network dropped.
    throw new Error("Can't reach the server. Is the backend running?")
  }
  // A crashed Flask route or a proxy error can return HTML, so don't assume JSON.
  const data = await res.json().catch(() => null)

  if (!res.ok) {
    if (res.status === 401 && !quiet401) unauthorizedHandler?.()
    const err = new Error(data?.error || `Request failed (${res.status}).`)
    err.status = res.status
    throw err
  }
  return data
}

const post = (path, body) => request(path, { method: 'POST', body: JSON.stringify(body) })
const put = (path, body) => request(path, { method: 'PUT', body: JSON.stringify(body) })
const del = (path) => request(path, { method: 'DELETE' })
// POST /api/ask -> { answer, recipes, ingredients, goals_used, memory }
// Each recipe includes calories/protein for RecipeCard and may include nutrition details.
export function askQuestion(question) {
  return request('/api/ask', {
    method: 'POST',
    body: JSON.stringify({ question }),
  })
}

// GET /api/recipes/<id> -> { id, title, ingredients, directions, link }
export function getRecipe(id) {
  return request(`/api/recipes/${encodeURIComponent(id)}`)
}
// GET /api/recipes/search?q=...&limit=8 -> { results: [{ id, title }] }
export function searchRecipes(q, { limit = 8, signal } = {}) {
  const params = new URLSearchParams({ q, limit: String(limit) })
  return request(`/api/recipes/search?${params}`, { signal })
}

// auth 

// GET /api/auth/me -> user, or null when nobody is logged in.
export async function getCurrentUser() {
  try {
    return await request('/api/auth/me', { quiet401: true })
  } catch (err) {
    if (err.status === 401) return null
    throw err
  }
}

export const login = (username, password) =>
  request('/api/auth/login', { method: 'POST', body: JSON.stringify({ username, password }), quiet401: true })

export const register = (username, email, password) => post('/api/auth/register', { username, email, password })

// POST /api/auth/guest -> a brand-new guest user, logged in
export const loginAsGuest = () => post('/api/auth/guest', {})

// Guest accounts are named guest-xxxxxxxx by the backend.
export const isGuest = (user) => Boolean(user?.username?.startsWith('guest-'))

export const logout = () => post('/api/auth/logout', {})

// goals  { goals: [{ name, value, progress, date }], date }

export const getGoals = () => request('/api/goals')

export const setGoal = (name, value) => put(`/api/goals/${encodeURIComponent(name)}`, { value })

//  meals 

// GET /api/meals?date= -> { date, meals: [meal], totals: { calories, protein, ...nutrients } }
// No date means today on the server's calendar (GOAL_TIMEZONE).
export function getMeals(date) {
  return request(date ? `/api/meals?date=${encodeURIComponent(date)}` : '/api/meals')
}

// GET /api/meals/history -> { days: [{ date, calories, protein, ...nutrients, meals }] }, oldest first
export function getMealHistory(days = 7, end) {
  const params = new URLSearchParams({ days: String(days) })
  if (end) params.set('end', end)
  return request(`/api/meals/history?${params}`)
}

// meal: { name, calories, protein, meal_type, recipe_id?, date?, ...nutrients? } -> created meal
// nutrients (optional, decimals allowed, null = not recorded): fat_g, carbs_g, fiber_g,
// sugars_g, sodium_mg, saturated_fat_g, cholesterol_mg. A total is null if no meal recorded it.
export const addMeal = (meal) => post('/api/meals', meal)

export const deleteMeal = (id) => del(`/api/meals/${encodeURIComponent(id)}`)

export const clearDay = (date) => del(`/api/meals?date=${encodeURIComponent(date)}`)

// recipe book 

// GET /api/recipe-book -> { recipes: [{ ...recipe, folder_ids, saved_at }] }
export const getRecipeBook = () => request('/api/recipe-book')

export const getRecipeBookFolders = () => request('/api/recipe-book/folders')

export const saveRecipe = (recipeId) => post('/api/recipe-book', { recipe_id: recipeId })

export const unsaveRecipe = (recipeId) => del(`/api/recipe-book/${encodeURIComponent(recipeId)}`)

