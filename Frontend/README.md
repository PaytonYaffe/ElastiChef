# ElastiChef frontend

The React (Vite) app for ElastiChef: log in, chat with the recipe assistant, and track
what you eat against daily calorie and protein goals. It talks to the Flask backend in
`../Backend`; see the [main README](../README.md) for setting up the whole project and
[`Backend/API.md`](../Backend/API.md) for the endpoints.

## Prerequisites

- [Node.js](https://nodejs.org/) 18+ (includes `npm`)
- The backend running at `http://localhost:5000` (see the main README). Without it,
  nothing past the login screen works.

## Getting started

1. Install dependencies:

   ```powershell
   npm install
   ```

2. Start the dev server:

   ```powershell
   npm run dev
   ```

3. Open the app at the URL printed in the terminal (usually
   [http://localhost:5173](http://localhost:5173)).

The dev server forwards every request starting with `/api` to Flask at
`http://127.0.0.1:5000` (see `vite.config.js`), so the code calls relative paths like
`/api/meals`, and the browser sends the login cookie along like any same-site request.

## What the app does

- **Log in.** Log in, create an account, or continue as a guest. Each guest gets
  a separate account that lasts until they log out. A guest can't log back in,
  so logging out takes a second click to confirm.
- **Recipe Assistant.** Questions go to `POST /api/ask`. The answer appears in the
  chat with up to 3 recipe cards, each showing the title, servings, and estimated
  calories and protein per serving.
- **Log a meal.** Click **Add to log** on a recipe card, or use the form in the goal
  tracker. You can edit the calories, protein, carbs and fat (a recipe card fills
  in its estimates), choose breakfast, lunch, dinner or snack,
  and optionally pick a past date. Meals are saved through `/api/meals`.
- **Goal tracker.** Shows today's calories and protein against the daily goals. A
  pie chart shows calories from carbs, protein and fat. **Reset day** deletes
  today's meals.

### Where data is kept

- Meals (name, calories, protein, meal type, date) are saved on the server.
- The calorie and protein goals shown in the tracker are kept in the page only
  (they start at 2000 calories and 120 g protein each time it loads). They aren't
  saved to `/api/goals` yet.
- Carbs and fat for today's meals are kept in the browser tab (`sessionStorage`, see
  `src/macroStorage.js`), not on the server. They survive a refresh but are lost when
  the tab closes. The pie chart only includes meals with carbs, protein and fat all
  filled in.

## Other commands

- `npm run build`: build a production bundle into `dist/`.
- `npm run preview`: preview the production build locally.
- `node --test src/macroStorage.test.js`: run the frontend tests (Node's built-in test runner).

## Project structure

```
src/
  main.jsx                  # React entry point
  App.jsx                   # Login state, page layout, and today's meal log
  api.js                    # fetch helpers for every backend call
  macroStorage.js           # carbs/fat for today's meals, kept in sessionStorage
  macroStorage.test.js      # tests for macroStorage.js
  mealTypes.js              # breakfast/lunch/dinner/snack, and a guess from the time of day
  index.css, App.css        # styles
  components/
    AuthScreen.jsx          # login, register, and continue as guest
    RecipeAssistant.jsx     # chat with the recipe assistant (/api/ask)
    RecipeCard.jsx          # one recipe from an answer, with "Add to log"
    GoalTracker.jsx         # goals, today's meals, the macro pie chart, and the add-meal form
public/                     # chef-hat logos
```
