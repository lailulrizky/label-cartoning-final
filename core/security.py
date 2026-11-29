"""Hash password (PBKDF2) dan helper peran pengguna."""
import hashlib
import hmac
import secrets

ITERATIONS = 200_000
ROLE_LABELS = {"operator": "Operator", "supervisor": "Supervisor", "admin": "Admin"}


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), ITERATIONS
    ).hex()
    return digest, salt


def verify_password(password, digest, salt):
    candidate, _ = hash_password(password, salt)
    return hmac.compare_digest(candidate, digest)


def is_staff(user):
    """Supervisor dan admin."""
    return user["role"] in ("supervisor", "admin")


def is_admin(user):
    return user["role"] == "admin"
