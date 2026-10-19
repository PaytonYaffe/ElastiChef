from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, login_manager
from app.models.foreign_keys import recipe_fk, user_fk


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)  # salted scrypt; the password itself is never stored

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def to_dict(self) -> dict:
        # never include password_hash
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


@login_manager.user_loader
def load_user(user_id: str) -> User | None:
    """Flask-Login calls this with the id from the login cookie on each request."""
    return db.session.get(User, int(user_id))


class RecipeBook(db.Model):
    __tablename__ = "recipe_books"

    user_id = user_fk(primary_key=True)
    recipe_id = recipe_fk(primary_key=True)
    folder_path = db.Column(db.String(512), nullable=True)
    added_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert
