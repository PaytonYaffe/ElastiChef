# ElastiChef API

Draft reference for the Flask backend. Every endpoint lives under `/api`. In
development the Vite server forwards `/api` to Flask on port 5000, so the
frontend calls relative paths like `fetch("/api/recipes")`.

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
  | 401 | Not logged in, or wrong username/password |
  | 403 | Logged in, but this action isn't allowed (e.g. editing a shared recipe) |
  | 404 | Not found, **or not yours** (see [Ownership](#ownership)) |
  | 409 | Conflict (username or email already registered) |
  | 429 / 502 / 503 | `/api/ask` only: model rate-limited, model failed, or search unavailable |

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
| `username` | 1–80 characters; surrounding spaces are trimmed |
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
which accounts exist.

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

`link` may be `null`. `owner_id` is `null` for shared recipes.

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

## Question answering

### `POST /api/ask`

```json
{"question": "What can I make with leeks?"}
```

`question` is required, up to 2000 characters. Returns an answer with numbered
sources matching the `[1]`, `[2]` citations in the text:

```json
{
  "answer": "Try the leek soup [1] ...",
  "sources": [{"n": 1, "source": "recipe", "id": 42, "title": "Leek Soup", "link": "https://..."}]
}
```

`503` if search or the model is unavailable, `429` if the model is rate-limited,
`502` if the model failed.

> **Not yet login-aware:** this endpoint doesn't require login and searches
> *every* recipe, including users' private ones. It needs the same ownership
> filter as `GET /api/recipes` before private recipes are used for real.

## Health

### `GET /api/health`

```json
{"status": "ok", "database": "...", "embedder": "...", "generator": "..."}
```

`status` is `ok`, `degraded` (e.g. no Gemini key; only `/api/ask` is affected),
or `down` (database unreachable, returned with `503`).
