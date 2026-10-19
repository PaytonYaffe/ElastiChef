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
