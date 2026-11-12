import { beforeEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { clearMacros, readMacros, writeMacros } from './macroStorage.js'

beforeEach(() => {
  const data = new Map()
  globalThis.sessionStorage = {
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: (key) => data.delete(key),
  }
})

test('stores per-user, per-day macro values and clears only the selected day', () => {
  const macros = { 12: { carbs: 50, fat: 10, macrosComplete: true } }
  writeMacros(1, '2026-11-11', macros)
  writeMacros(1, '2026-11-10', macros)
  assert.deepEqual(readMacros(1, '2026-11-11'), macros)
  assert.deepEqual(readMacros(2, '2026-11-11'), {})
  clearMacros(1, '2026-11-11')
  assert.deepEqual(readMacros(1, '2026-11-11'), {})
  assert.deepEqual(readMacros(1, '2026-11-10'), macros)
})

test('rejects invalid stored macro values instead of using them', () => {
  sessionStorage.setItem('elastichef:macros:1:2026-11-11', '{"12":{"carbs":null,"fat":10,"macrosComplete":true}}')
  assert.throws(() => readMacros(1, '2026-11-11'), /Invalid stored macro data/)
})

test('preserves fractional protein, carbs and fat in the current tab', () => {
  const macros = { 12: { chartProtein: 24.5, carbs: 35.25, fat: 9.75, macrosComplete: true } }
  writeMacros(1, '2026-11-11', macros)
  assert.deepEqual(readMacros(1, '2026-11-11'), macros)
})
