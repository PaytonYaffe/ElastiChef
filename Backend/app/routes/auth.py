"""Accounts and login sessions (Flask-Login).

    POST /api/auth/register  {"username", "email", "password"}  ->  201 {user}, logged in
    POST /api/auth/login     {"username", "password"}           ->  {user}, logged in
    POST /api/auth/logout                                        ->  204
    GET  /api/auth/me                                            ->  {user}, or 401

Logging in sets a signed session cookie that the browser sends back on every
request; routes read the user from `flask_login.current_user`. Anything marked
`@login_required` answers 401 JSON without it.
"""
import secrets
from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash
from app.extensions import db, login_manager
from app.models.user import User

bp = Blueprint("auth", __name__, url_prefix="/api/auth")

MIN_PASSWORD_CHARS = 8
# Hashing is deliberately slow, so cap the input rather than hash megabytes.
MAX_PASSWORD_CHARS = 256
MAX_USERNAME_CHARS = User.username.type.length
MAX_EMAIL_CHARS = User.email.type.length

# Checked against when the username doesn't exist, so a wrong username takes as
# long as a wrong password and response times don't reveal which accounts exist.
_DUMMY_HASH = generate_password_hash("not a real password")
GUEST_PREFIX = "guest-"

def _username_is(username: str):
    # Usernames keep the case they were registered with but match regardless of
    # it, so 'Alice' and 'alice' can't be two accounts (see the index on User).
    return func.lower(User.username) == username.lower()


@login_manager.unauthorized_handler
def _unauthorized():
    # The default redirects to a login page; this is a JSON API.
    return jsonify(error="Log in first."), 401


def _validate_registration(body) -> tuple[dict, str | None]:
    if not isinstance(body, dict):
        return {}, "Request body must be a JSON object."
    username, email, password = body.get("username"), body.get("email"), body.get("password")

    if not isinstance(username, str) or not username.strip():
        return {}, "'username' must be a non-empty string."
    username = username.strip()
    if len(username) > MAX_USERNAME_CHARS:
        return {}, f"'username' must be at most {MAX_USERNAME_CHARS} characters."

    if username.lower().startswith(GUEST_PREFIX):
           return {}, f"Usernames can't start with '{GUEST_PREFIX}'."
    if not isinstance(email, str):
        return {}, "'email' must be a string."
    email = email.strip().lower()
    local, _, domain = email.partition("@")
    if not local or "." not in domain or len(email) > MAX_EMAIL_CHARS:
        return {}, "'email' must be a valid email address."

    if not isinstance(password, str) or not MIN_PASSWORD_CHARS <= len(password) <= MAX_PASSWORD_CHARS:
        return {}, f"'password' must be {MIN_PASSWORD_CHARS} to {MAX_PASSWORD_CHARS} characters."

    return {"username": username, "email": email, "password": password}, None

# POST /api/auth/register  {"username", "email", "password"}  ->  201 {user}, logged in
@bp.post("/register")
def register():
    fields, error = _validate_registration(request.get_json(silent=True))
    if error:
        return jsonify(error=error), 400

    taken = db.session.scalar(select(User).where(
        or_(_username_is(fields["username"]), User.email == fields["email"])))
    if taken is not None:
        return jsonify(error="That username or email is already registered."), 409

    user = User(username=fields["username"], email=fields["email"])
    user.set_password(fields["password"])
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        # Someone registered the same name between the check above and here.
        db.session.rollback()
        return jsonify(error="That username or email is already registered."), 409

    login_user(user)
    return jsonify(user.to_dict()), 201

# POST /api/auth/guest                                         ->  201 {user}, logged in as a new guest
@bp.post("/login")
def login():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Request body must be a JSON object."), 400
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify(error="'username' and 'password' are required."), 400
    if len(password) > MAX_PASSWORD_CHARS:
        # No account can have a longer one, and hashing it would be expensive.
        return jsonify(error="Wrong username or password."), 401

    user = db.session.scalar(select(User).where(_username_is(username.strip())))
    if user is None:
        check_password_hash(_DUMMY_HASH, password)  # same cost as a real check
        return jsonify(error="Wrong username or password."), 401
    if not user.check_password(password):
        return jsonify(error="Wrong username or password."), 401

    login_user(user)
    return jsonify(user.to_dict())
# guest 
@bp.post("/guest")
def guest():
    """Log in as a brand-new guest account: no username or password to enter.

       Each call creates its own account, so guests never see each other's meals
       or saved recipes, and every route that needs login works unchanged. The
       password is random and never returned, so once a guest logs out (or the
       cookie is cleared) that account can't be reached again. The login is
       remembered, so a guest keeps their data across browser restarts until then.
    """
    for _ in range(5):  # 8 hex chars rarely collide; retry if one does
        tag = secrets.token_hex(4)
        user = User(username=f"{GUEST_PREFIX}{tag}", email=f"{GUEST_PREFIX}{tag}@guest.invalid")
        user.set_password(secrets.token_urlsafe(32))
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            continue
        login_user(user, remember=True)
        return jsonify(user.to_dict()), 201
    return jsonify(error="Couldn't create a guest account. Try again."), 503
# POST /api/auth/logout                                        ->  204
@bp.post("/logout")
def logout():
    # No login required: logging out twice is harmless.
    logout_user()
    return "", 204

# GET  /api/auth/me                                            ->  {user}, or 401
@bp.get("/me")
@login_required
def me():
    return jsonify(current_user.to_dict())
