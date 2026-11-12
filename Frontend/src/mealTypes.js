export const MEAL_TYPES = ['breakfast', 'lunch', 'dinner', 'snack']

export function guessMealType() {
  const hour = new Date().getHours()
  if (hour < 11) return 'breakfast'
  if (hour < 15) return 'lunch'
  if (hour >= 17 && hour < 22) return 'dinner'
  return 'snack'
}

export function toMealType(category) {
  const type = String(category ?? '').toLowerCase()
  return MEAL_TYPES.includes(type) ? type : guessMealType()
}
