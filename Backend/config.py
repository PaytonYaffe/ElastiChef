import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Signs the login cookie; anyone who has it can log in as any user.
    SECRET_KEY = os.environ.get("SECRET_KEY")
    # The login cookie is already HttpOnly (Flask's default), so page scripts
    # can't read it. Lax keeps browsers from sending it on cross-site POSTs,
    # and Secure (set it once we serve HTTPS) keeps it off plain HTTP.
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"

    # Goal progress starts over at midnight in this timezone (an IANA name).
    GOAL_TIMEZONE = os.environ.get("GOAL_TIMEZONE", "UTC")
