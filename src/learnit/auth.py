"""Production-grade authentication utilities: scrypt password hashing & DB-backed opaque sessions."""

import hashlib
import hmac
import secrets
import time
from typing import Any, Dict, Optional

SESSION_COOKIE = "learnit_session"
SESSION_TTL_SEC = 60 * 60 * 24 * 30  # 30 days persistent login


def hash_password(password: str) -> str:
    """Hash a password with a random 16-byte salt using scrypt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against scrypt$salt$hash (or legacy salt:hash)."""
    try:
        if stored_hash.startswith("scrypt$"):
            _, salt_hex, digest_hex = stored_hash.split("$", 2)
        else:
            salt_hex, digest_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_session_token() -> str:
    """Generate a cryptographically secure opaque session token."""
    return secrets.token_urlsafe(32)


def hash_session_token(raw_token: str) -> str:
    """Hash the raw cookie token with SHA-256 before storing in the database."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def session_expiry_ts() -> int:
    """Return Unix timestamp when a new session expires."""
    return int(time.time()) + SESSION_TTL_SEC


def is_https_request(headers: Dict[str, str], scheme: str) -> bool:
    """Detect HTTPS behind reverse proxies (Vercel, Render, Railway, Cloudflare)."""
    forwarded = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return scheme.lower() == "https" or forwarded == "https"
