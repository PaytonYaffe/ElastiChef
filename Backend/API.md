# ElastiChef API

Reference for every endpoint the Flask backend exposes. Every endpoint lives
under `/api`. In development the Vite server forwards `/api` to Flask on port
5000, so the frontend calls relative paths like `fetch("/api/recipes")`.

| Area | Endpoints | Login |
|------|-----------|-------|
| [Authentication](#authentication) | `/api/auth/register`, `/login`, `/guest`, `/logout`, `/me` | — |
| [Recipes](#recipes) | `/api/recipes`, `/api/recipes/<id>`, `/api/recipes/<id>/nutrition` | Only to create or change recipes |
| [Recipe book](#recipe-book) | `/api/recipe-book`, `/api/recipe-book/folders` | Required |
| [Goals](#goals) | `/api/goals` | Required |
| [Meals](#meals) | `/api/meals`, `/api/meals/history` | Required |
| [Question answering](#question-answering) | `/api/ask` | Optional (personalizes the answer) |
| [Recommendations](#recommendations) | `/api/recommendations` | Required |
| [Health](#health) | `/api/health` | — |

"Login required" means a logged-in account; guest accounts count.

## Conventions

- **JSON in, JSON out.** Send request bodies with `Content-Type: application/json`.
  A body that is missing, isn't JSON, or isn't a JSON object is a `400`.
- **Errors** always look like `{"error": "Human-readable message."}`.
- **Status codes**

  | Code | Meaning |
  |------|---------|
  | 200 | OK |
  | 201 | Created |
  | 204 | Done, no body |
  | 400 | The request body or parameters are invalid |
  | 401 | Not logged in (`{"error": "Log in first."}`), or wrong username/password |
  | 403 | Logged in, but this action isn't allowed (e.g. editing a shared recipe) |
  | 404 | Not found, **or not yours** (see [Ownership](#ownership)) |
  | 409 | Conflict (username or email already registered, folder name taken) |
  | 429 | Gemini is rate-limited (`/api/ask`, nutrition) |
  | 502 | Gemini failed to produce a result (`/api/ask`, nutrition) |
  | 503 | A dependency is unavailable: database, search, or Gemini (e.g. no `GEMINI_API_KEY`) |

## Authentication

Login uses a **session cookie** (Flask-Login). Register or log in, and the
response sets a signed `session` cookie; the browser sends it back on every
later request automatically, so the frontend doesn't store or attach anything.

- The cookie is `HttpOnly` (JavaScript can't read it) and `SameSite=Lax` (not
  sent on cross-site POSTs). Set `SESSION_COOKIE_SECURE=true` once served over HTTPS.
- It's signed with `SECRET_KEY`; editing it invalidates it. Changing
  `SECRET_KEY` logs everyone out.
- On page load, call `GET /api/auth/me` to find out whether someone is logged in.

### `POST /api/auth/register`

Creates an account and logs it in.

```json
{"username": "alice", "email": "alice@example.com", "password": "at least 8 chars"}
```

| Field | Rules |
|-------|-------|
| `username` | 1–80 characters; surrounding spaces are trimmed. Unique regardless of case (`Alice` and `alice` can't both exist), and can't start with `guest-` (reserved for [guest accounts](#post-apiauthguest)) |
| `email` | a valid-looking address, up to 120 characters; stored lowercase |
| `password` | 8–256 characters; stored as a salted scrypt hash, never as text |

`201` with the [user](#user-object). `400` for invalid fields, `409` if the
username or email is taken.

### `POST /api/auth/login`

```json
{"username": "alice", "password": "..."}
```

`200` with the [user](#user-object). `401 {"error": "Wrong username or password."}`
whether the username or the password was wrong, so the response doesn't reveal
which accounts exist. The username matches regardless of case.

### `POST /api/auth/guest`

Creates a brand-new guest account and logs it in; no body needed. `201` with the
[user](#user-object), whose username is `guest-` plus 8 random hex characters
(e.g. `guest-3f9a1c2e`) and whose email is `<username>@guest.invalid`.

- Each call makes a separate account, so guests never see each other's data,
  and every login-required route works for them unchanged.
- The password is random and never returned. The login is remembered across
  browser restarts, but once the guest logs out or the cookie is cleared, the
  account can't be reached again.
- `503` in the unlikely case that 5 random names in a row are taken.

### `POST /api/auth/logout`

`204`. Safe to call when already logged out.

### `GET /api/auth/me`

`200` with the logged-in [user](#user-object), or `401` when logged out.

### User object

```json
{"id": 1, "username": "alice", "email": "alice@example.com", "created_at": "2026-10-19T18:00:00"}
```

## Recipes

### Ownership

There are two kinds of recipe:

- **Shared** (`owner_id: null`): the catalog loaded by `DataLoading/`. Anyone,
  logged in or not, can read them. Nobody can change them through the API (`403`).
- **Owned** (`owner_id` set): created by a logged-in user. Only the owner can
  see, edit, or delete them.

Someone else's recipe answers `404`, the same as one that doesn't exist, so
guessing ids doesn't reveal which private recipes exist. The owner always comes
from the login session; an `owner_id` in a request body is ignored.

Deleting a user deletes the recipes they own. Deleting a recipe deletes its
embedding, ingredient metadata, and every recipe book entry for it.

### Recipe object

```json
{
  "id": 42,
  "owner_id": 1,
  "title": "Garlic Soup",
  "ingredients": "garlic, stock, ...",
  "directions": "Simmer ...",
  "link": "https://..."
}
```

`link` may be `null`. `owner_id` is `null` for shared recipes. `ingredients`
and `directions` are stored text: for shared recipes that's the dataset's JSON
list of lines as a string (e.g. `"[\"1 c. brown sugar\", ...]"`), and for owned
recipes whatever the owner sent. Dataset links usually have no `http://`.

### `GET /api/recipes`

Lists the recipes the caller can see (shared ones, plus their own), newest first.

| Query parameter | Default | Notes |
|-----------------|---------|-------|
| `page` | 1 | A page past the end returns an empty list, not an error |
| `per_page` | 20 | Capped at 100 |
| `q` | — | Case-insensitive substring match on title or ingredients |
| `mine` | `false` | `true` lists only the caller's own recipes (`401` when logged out) |

```json
{"recipes": [/* recipe objects */], "page": 1, "per_page": 20, "total": 57, "pages": 3}
```

### `GET /api/recipes/<id>`

`200` with the recipe, or `404` if it doesn't exist or belongs to someone else.

### `POST /api/recipes` (login required)

```json
{"title": "Soup", "ingredients": "onion, water", "directions": "Boil.", "link": "https://..."}
```

`title`, `ingredients` and `directions` are required non-empty strings
(`title` up to 512 characters); whitespace is trimmed. `link` is optional; `null`
or `""` means no link. `201` with the new recipe, owned by the caller.

### `PUT /api/recipes/<id>` (owner only)

Replaces the recipe: `title`, `ingredients` and `directions` are all required,
`link` is optional. `200` with the updated recipe.

### `PATCH /api/recipes/<id>` (owner only)

Changes only the fields sent; at least one is required. `{"link": null}` clears
the link. `200` with the updated recipe.

### `DELETE /api/recipes/<id>` (owner only)

`204`.

For `PUT`, `PATCH` and `DELETE`: `401` when logged out, `403` for a shared
recipe, `404` for a missing recipe or someone else's.

> **Known gap:** editing a recipe doesn't recompute its embedding or ingredient
> metadata, so `/api/ask` and ingredient search use the old text until it's re-indexed.

### `GET /api/recipes/<id>/nutrition`

Estimates what each ingredient line adds to the recipe (calories, protein, fat,
carbs, fiber, sugars, sodium), plus totals and per-serving values. No login
needed; someone else's private recipe answers `404`, like a missing one. How it
works is described in the main README ("Nutrition breakdown").

```json
{
  "recipe_id": 1,
  "title": "No-Bake Nut Cookies",
  "estimated": true,
  "servings_estimate": 12,
  "ingredients": [
    {
      "line": "1 c. firmly packed brown sugar",
      "ingredient": "brown sugar",
      "usda_food": "Sugars, brown",
      "usda_link": "https://fdc.nal.usda.gov/food-details/.../nutrients",
      "grams": 220.0,
      "calories": 836, "protein_g": 0.3, "fat_g": 0.0, "carbs_g": 215.8,
      "fiber_g": 0.0, "sugars_g": 213.9, "sodium_mg": 61.6,
      "note": "Assumed 1 cup packed brown sugar = 220 g."
    }
  ],
  "totals": {"calories": 2165, "protein_g": 40.1, "fat_g": 98.0, "carbs_g": 290.3,
             "fiber_g": 12.0, "sugars_g": 230.5, "sodium_mg": 950.0},
  "per_serving": {"calories": 180, "protein_g": 3.3, "...": "..."},
  "unmatched": ["salt to taste"]
}
```

- Every number is an estimate (`"estimated": true`). An ingredient line's fields
  other than `line` may be `null` when it couldn't be matched or weighed.
- `per_serving` is `null` when the number of servings couldn't be estimated.
- Lines with no amount ("salt to taste") are listed in `unmatched`, never guessed.
- The first request for a recipe uses 1 Gemini request; repeats are free until
  the server restarts.

`404` for a missing or someone else's recipe, `429` if Gemini is rate-limited,
`502` if the breakdown failed, `503` if Gemini isn't configured.

## Recipe book

Each user's saved recipes, organised into folders. **Every recipe book route
needs login** and only sees the logged-in user's book; someone else's folder
answers `404`, like a missing one.

A saved recipe is either **unfiled** or in **one or more folders**, never both:

- Saving a recipe into a folder while it's unfiled moves it into that folder.
- Taking a recipe out of its last folder leaves it saved, unfiled.
- Deleting a folder deletes its subfolders too. Recipes that were only in those
  folders stay saved, unfiled.
- To move a recipe between folders, save it into the new folder, then remove it
  from the old one (in that order, or it passes through unfiled).

### Folder object

```json
{"id": 3, "name": "Cakes", "parent_id": 1, "created_at": "2026-10-19T18:00:00"}
```

`parent_id` is `null` for a top-level folder. Folders form a tree; the API
returns them flat, and the frontend builds the tree from `parent_id`.

### Saved recipe object

A [recipe object](#recipe-object) plus:

```json
{"folder_ids": [1, 3], "saved_at": "2026-10-19T18:00:00"}
```

`folder_ids` is empty for an unfiled recipe. `saved_at` is when it was first saved.

### `GET /api/recipe-book/folders`

```json
{"folders": [/* folder objects, sorted by name */]}
```

### `POST /api/recipe-book/folders`

```json
{"name": "Cakes", "parent_id": 1}
```

`name` is 1–512 characters (trimmed); `parent_id` is optional (top level).
`201` with the folder. `404` if the parent isn't one of your folders, `409` if
a folder with that name is already in the same place.

### `PATCH /api/recipe-book/folders/<id>`

Renames and/or moves a folder; send `name`, `parent_id`, or both
(`"parent_id": null` moves it to the top level). `200` with the folder. `400`
for moving a folder inside itself or one of its own subfolders, `409` for a
name clash.

### `DELETE /api/recipe-book/folders/<id>`

`204`. Deletes subfolders too; see above for what happens to their recipes.

### `GET /api/recipe-book`

Lists saved recipes, most recently saved first.

| Query parameter | Notes |
|-----------------|-------|
| `folder_id` | Only recipes directly in this folder (not its subfolders). `none` lists unfiled recipes. Omit for the whole book. |

```json
{"recipes": [/* saved recipe objects */]}
```

Not paginated: a recipe book is expected to stay small.

### `POST /api/recipe-book`

Saves a recipe, optionally into a folder.

```json
{"recipe_id": 42, "folder_id": 3}
```

`201` with the saved recipe, or `200` if it was already there (saving with no
`folder_id` when the recipe is already in a folder is also a no-op `200`).
`404` for a recipe you can't see (missing, or someone else's private one) or a
folder that isn't yours.

### `DELETE /api/recipe-book/<recipe_id>`

Unsaves the recipe: removes it from every folder. `204`, or `404` if it isn't saved.

### `DELETE /api/recipe-book/<recipe_id>/folders/<folder_id>`

Takes the recipe out of one folder. `204`, or `404` if it isn't in that folder.

## Goals

Daily targets such as calories or protein. **Every goal route needs login** and
only sees the logged-in user's goals; someone else's goal answers `404`.

### Goal object

```json
{"name": "calories", "value": 2000, "progress": 850, "date": "2026-10-19"}
```

`value` is the daily target. `progress` is the amount logged so far on `date`,
the current day in the server's `GOAL_TIMEZONE`.

### Midnight reset

Progress starts over at midnight in `GOAL_TIMEZONE` (default `UTC`). No job runs
at midnight: each goal remembers which day its progress belongs to, so on a new
day it reads as `0`, and the first log of the day starts from `0`. The target
(`value`) never resets. Old days' progress isn't kept.

### `GET /api/goals`

```json
{"goals": [/* goal objects, sorted by name */], "date": "2026-10-19"}
```

### `PUT /api/goals/<name>`

Creates the goal or changes its target; progress is kept. `<name>` is 1–512
characters. `201` when created, `200` when updated.

```json
{"value": 2000}
```

`value` is a whole number from 1 to 1,000,000.

### `DELETE /api/goals/<name>`

`204`, or `404` if there's no such goal.

### `POST /api/goals/<name>/progress`

Adds to today's progress, e.g. when logging a meal. A negative `amount` undoes
a mistake; progress never drops below 0 and may go past the target.

```json
{"amount": 450}
```

`200` with the goal.

### `PUT /api/goals/<name>/progress`

Sets today's progress outright.

```json
{"progress": 1200}
```

### `POST /api/goals/reset`

Sets today's progress to 0 for every goal (the tracker's "Reset day" button).
Returns the same shape as `GET /api/goals`.

## Meals

What the user ate, day by day. **Every meal route needs login** and only sees
the logged-in user's meals; someone else's meal answers `404`, like a missing one.

"Today" is the current day in `GOAL_TIMEZONE`, the same day boundary goals use.
Meals can be logged for past days but not future ones; a malformed or future
date is a `400`. A day's totals are the
sum of its meals, so deleting a meal corrects them by itself. Logging a meal
doesn't change [goal](#goals) progress.

### Meal object

```json
{
  "id": 17, "recipe_id": 102102, "name": "Rice With Chicken",
  "calories": 449, "protein": 40,
  "fat_g": 18.9, "carbs_g": 35.2, "fiber_g": null, "sugars_g": null,
  "sodium_mg": null, "saturated_fat_g": null, "cholesterol_mg": null,
  "meal_type": "dinner", "date": "2026-10-20", "logged_at": "2026-10-20T23:15:00"
}
```

- `calories` and `protein` (grams) are whole numbers.
- The other nutrients are optional decimals; `null` means not recorded, which
  is not the same as `0`.
- `recipe_id` is the recipe it came from, or `null` for a free-text meal ("protein bar").
- `meal_type` is `breakfast`, `lunch`, `dinner`, or `snack`.

### `GET /api/meals`

One day's meals, oldest first, and their totals.

| Query parameter | Default | Notes |
|-----------------|---------|-------|
| `date` | today | `YYYY-MM-DD`, not in the future |

```json
{
  "date": "2026-10-20",
  "meals": [/* meal objects */],
  "totals": {"calories": 1450, "protein": 95, "fat_g": 40.5, "carbs_g": null, "...": "..."}
}
```

A nutrient's total sums only the meals that recorded it, and is `null` if none did.

### `GET /api/meals/history`

Daily totals for a range of days ending on `end`, oldest first. Every day is
listed, including days with no meals, so a chart has no gaps.

| Query parameter | Default | Notes |
|-----------------|---------|-------|
| `days` | 7 | 1–90 |
| `end` | today | `YYYY-MM-DD`, not in the future |

```json
{"days": [
  {"date": "2026-10-14", "calories": 0, "protein": 0, "meals": 0, "fat_g": null, "carbs_g": null, "...": "..."},
  {"date": "2026-10-15", "calories": 1820, "protein": 110, "meals": 4, "fat_g": 61.0, "...": "..."}
]}
```

`meals` is the number of meals logged that day. Nutrient totals follow the same
rule as above.

### `POST /api/meals`

```json
{"name": "Rice With Chicken", "calories": 449, "protein": 40, "fat_g": 18.9, "carbs_g": 35.2,
 "meal_type": "dinner", "recipe_id": 102102, "date": "2026-10-20"}
```

| Field | Rules |
|-------|-------|
| `name` | Required, 1–512 characters (trimmed) |
| `calories`, `protein` | Whole numbers from 0 to 100,000 (`12.0` is accepted, `12.5` isn't); default 0. At least one must be above 0 |
| `fat_g`, `carbs_g`, `fiber_g`, `sugars_g`, `sodium_mg`, `saturated_fat_g`, `cholesterol_mg` | Optional numbers from 0 to 100,000, decimals allowed; missing or `null` means not recorded |
| `meal_type` | Optional, default `snack` |
| `recipe_id` | Optional; must be a recipe the caller can see (`404` otherwise) |
| `date` | Optional, default today; not in the future |

`201` with the meal.

### `DELETE /api/meals/<id>`

`204`, or `404` if there's no such meal of yours.

### `DELETE /api/meals`

Deletes every meal on one day (the tracker's "Reset day" button). `date` query
parameter as in `GET /api/meals`, default today. `204`.

## Question answering

### `POST /api/ask`

```json
{"question": "What can I make with leeks?"}
```

`question` is required, up to 2000 characters (trimmed). Login is optional.
Answers using only the recipes and USDA nutrition facts it retrieves; the
pipeline is described in the main README ("Asking questions (RAG)").

- **Ingredients** named in the question filter the recipes: "chicken and rice
  but no garlic" includes `chicken` and `rice` and excludes `garlic` and
  related names. Excluding a major allergen ("dairy free", "nut allergy") also
  excludes ingredients labelled with it. Never present results as allergy-safe.
- **Visibility:** only shared recipes and the caller's own private ones are searched.
- **Logged in** (guests too): the user's goals with today's progress, and their
  saved recipes, are given to Gemini. The average of their saved recipes
  ("taste") steers open-ended questions that name no ingredients.

```json
{
  "answer": "Here are dinner recipes featuring chicken and rice: ... Rice With Chicken Or Turkey And Cheese ...",
  "recipes": [
    {
      "n": 1, "id": 102102, "title": "Rice With Chicken Or Turkey And Cheese",
      "description": null, "category": null,
      "ingredients": ["1 onion, chopped", "1 1/2 c. diced chicken or turkey", "..."],
      "directions": ["Measure fat into pan and heat over medium heat.", "..."],
      "link": "http://www.cookbooks.com/Recipe-Details.aspx?id=178341",
      "servings": 6, "calories": 449, "protein": 40.0, "carbs": 35.2, "fat": 18.9,
      "nutrition": {
        "estimated": true, "servings_estimate": 6,
        "per_serving": {"calories": 449, "protein_g": 40.0, "...": "..."},
        "totals": {"calories": 2694, "protein_g": 240.0, "...": "..."}
      }
    }
  ],
  "ingredients": {"include": ["chicken", "rice"], "exclude": []},
  "goals_used": [{"name": "protein", "value": 120, "progress": 70, "date": "2026-10-20"}],
  "memory": {"used_favorites": false}
}
```

| Field | Notes |
|-------|-------|
| `answer` | Plain text. Refers to recipes by name; it has no `[1]`-style citations |
| `recipes` | Up to 3, best first. `n` is the recipe's rank among all passages Gemini saw, so it may skip numbers |
| `recipes[].ingredients`, `directions` | Lists of lines |
| `recipes[].link` | A full URL, or `null` |
| `recipes[].description`, `category` | Always `null` (not in the dataset) |
| `recipes[].servings`, `calories`, `protein`, `carbs`, `fat` | Per-serving estimates (grams for protein, carbs and fat), from the [nutrition breakdown](#get-apirecipesidnutrition). When the serving count is unknown, the whole recipe counts as 1 serving. All `null` when `nutrition` is `null` |
| `recipes[].nutrition` | All nutrients per serving and in total, or `null` if the breakdown failed (e.g. Gemini busy); the answer still goes out |
| `ingredients` | The ingredients found in the question and used to filter |
| `goals_used` | The [goals](#goal-object) given to Gemini; `[]` when logged out |
| `memory.used_favorites` | Whether the user's saved recipes were used |

Each question uses 1 Gemini request for the answer, plus 1 per returned recipe
whose nutrition hasn't been worked out since the server started.

`400` for a missing or too-long question, `429` if Gemini is rate-limited, `502`
if Gemini failed, `503` if search or Gemini is unavailable.

## Recommendations

### `GET /api/recommendations` (login required)

Recipes similar to the ones the user saved in their [recipe book](#recipe-book).
Uses no Gemini quota.

| Query parameter | Default | Notes |
|-----------------|---------|-------|
| `k` | 5 | How many to return, 1–20 |

```json
{"recipes": [{"id": 512, "title": "Chicken Tetrazzini", "link": "https://...", "distance": 0.214}],
 "based_on": 7}
```

- The recipes closest to the average vector of the user's saved recipes,
  leaving out ones already saved and ones with the same name as a saved or
  already-picked recipe (the dataset has many near-copies).
- `distance` is cosine distance: smaller is more similar.
- `based_on` is the number of saved recipes. With nothing saved, the response
  is `{"recipes": [], "based_on": 0}`.

`400` for a bad `k`, `503` if search is unavailable.

## Health

### `GET /api/health`

```json
{"status": "ok", "database": "...", "embedder": "...", "generator": "..."}
```

`status` is `ok`, `degraded` (e.g. no Gemini key; only `/api/ask` is affected),
or `down` (database unreachable, returned with `503`).
