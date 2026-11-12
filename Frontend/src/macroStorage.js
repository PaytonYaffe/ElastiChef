function key(userId, date) {
  return `elastichef:macros:${userId}:${date}`
}

export function readMacros(userId, date) {
  const raw = sessionStorage.getItem(key(userId, date))
  if (raw === null) return {}
  const values = JSON.parse(raw)
  if (!values || typeof values !== 'object' || Array.isArray(values)) {
    throw new Error('Invalid stored macro data.')
  }
  for (const value of Object.values(values)) {
    if (!value || typeof value !== 'object' ||
        typeof value.macrosComplete !== 'boolean' ||
        (value.chartProtein != null && (typeof value.chartProtein !== 'number' || !Number.isFinite(value.chartProtein) || value.chartProtein < 0)) ||
        ![value.carbs, value.fat].every((n) => n === null || (typeof n === 'number' && Number.isFinite(n) && n >= 0)) ||
        (value.macrosComplete && (value.carbs === null || value.fat === null))) {
      throw new Error('Invalid stored macro data.')
    }
  }
  return values
}

export function writeMacros(userId, date, values) {
  sessionStorage.setItem(key(userId, date), JSON.stringify(values))
}

export function clearMacros(userId, date) {
  sessionStorage.removeItem(key(userId, date))
}
