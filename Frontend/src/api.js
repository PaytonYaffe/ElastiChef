// Thin wrappers around the Flask API. Every error response from the backend
// looks like { "error": "..." }, so failures throw an Error with that message.

async function request(path, options = {}) {
    let res
    try {
    res = await fetch(path, {
      ...options,
      headers: { 'Content-Type': 'application/json', ...options.headers },
    })
  } catch {
    // fetch only throws when the request never got a response:
    // the backend is down, the proxy is misconfigured, or the network dropped.
    throw new Error("Can't reach the server. Is the backend running?")
  }
  // A crashed Flask route or a proxy error can return HTML, so don't assume JSON.
  const data = await res.json().catch(() => null)

  if (!res.ok) {
    throw new Error(data?.error || `Request failed (${res.status}).`)
  }
  return data
}

// POST /api/ask -> { answer: string, sources: [{ n, source, id, title, link }] }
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
