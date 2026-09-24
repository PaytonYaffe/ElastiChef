"""HTTP endpoints, one blueprint per module, all mounted under `/api`.

Each module exposes a `bp` that `create_app()` registers. Keep request parsing
and response shaping here; the actual work lives in `app.models` and `app.rag`.
"""
