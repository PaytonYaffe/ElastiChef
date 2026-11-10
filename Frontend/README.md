# ElastiChef

A simple React frontend prototype for a recipe/nutrition assistant. Helps people track daily
calorie/protein goals and get recipe suggestions (currently mocked, will be backed by a RAG LLM
later).

## Prerequisites

- [Node.js](https://nodejs.org/) 18+ (includes `npm`)

## Getting started

1. Install dependencies:

   ```powershell
   npm install
   ```

2. Start the dev server:

   ```powershell
   npm run dev
   ```

3. Open the app in your browser at the URL printed in the terminal (usually
   [http://localhost:5173](http://localhost:5173)).

## Testing the chat recipe log

The meal backend does not need to exist yet. Log in (or continue as a guest), enter
`/test-add-meal` in the Recipe Assistant, and submit it. The frontend injects the dummy
JSON in `src/testRecipeData.js` and randomly displays one recipe from the test pool. Click
**Add to log**, edit or confirm the calories and protein, then click **Confirm and add** to update the
totals and add the recipe to **Today's recipe log**.

This test command never calls `/api/ask` or `/api/meals`. Refreshing the page clears the
frontend-only log.

## Other commands

- `npm run build` — build a production bundle into `dist/`.
- `npm run preview` — locally preview the production build.

## Project structure

```
src/
  main.jsx                     # React entry point
  App.jsx                      # Page layout
  components/
    GoalTracker.jsx             # Calorie/protein goal + meal logging
    RecipeAssistant.jsx         # Chat-style recipe suggestions (mocked)
```

## Notes

Recipe suggestions in `RecipeAssistant.jsx` are placeholder logic (`getMockSuggestions`). Replace
this with a real API call once the RAG LLM backend is available.
