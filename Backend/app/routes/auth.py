"""Accounts and login sessions (Flask-Login).

    POST /api/auth/register  {"username", "email", "password"}  ->  201 {user}, logged in
    POST /api/auth/login     {"username", "password"}           ->  {user}, logged in
    POST /api/auth/logout                                        ->  204
    GET  /api/auth/me                                            ->  {user}, or 401

Logging in sets a signed session cookie that the browser sends back on every
request; routes read the user from `flask_login.current_user`. Anything marked
`@login_required` answers 401 JSON without it.
"""

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import or_, select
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

    if not isinstance(email, str):
        return {}, "'email' must be a string."
    email = email.strip().lower()
    local, _, domain = email.partition("@")
    if not local or "." not in domain or len(email) > MAX_EMAIL_CHARS:
        return {}, "'email' must be a valid email address."

    if not isinstance(password, str) or not MIN_PASSWORD_CHARS <= len(password) <= MAX_PASSWORD_CHARS:
        return {}, f"'password' must be {MIN_PASSWORD_CHARS} to {MAX_PASSWORD_CHARS} characters."

    return {"username": username, "email": email, "password": password}, None


@bp.post("/register")
def register():
    fields, error = _validate_registration(request.get_json(silent=True))
    if error:
        return jsonify(error=error), 400

    taken = db.session.scalar(select(User).where(
        or_(User.username == fields["username"], User.email == fields["email"])))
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


@bp.post("/login")
def login():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Request body must be a JSON object."), 400
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify(error="'username' and 'password' are required."), 400

    user = db.session.scalar(select(User).where(User.username == username.strip()))
    if user is None:
        check_password_hash(_DUMMY_HASH, password)  # same cost as a real check
        return jsonify(error="Wrong username or password."), 401
    if not user.check_password(password):
        return jsonify(error="Wrong username or password."), 401

    login_user(user)
    return jsonify(user.to_dict())


@bp.post("/logout")
def logout():
    # No login required: logging out twice is harmless.
    logout_user()
    return "", 204


@bp.get("/me")
@login_required
def me():
    return jsonify(current_user.to_dict())
