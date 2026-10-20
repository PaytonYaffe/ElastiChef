"""Small pieces shared by the route modules. Not a blueprint."""

from flask import Blueprint
from flask_login import login_required


def require_login(bp: Blueprint) -> None:
    """Applies @login_required to every route in `bp`."""
    bp.before_request(login_required(lambda: None))


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)  # True is an int in Python
