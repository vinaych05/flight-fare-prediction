"""
Authentication, Password Hashing & Stateless HS256 JWT Authorization
Loads .env safely before signing keys, verifies token algorithm explicitly,
and checks live user role/active status in MongoDB Atlas.
"""

import os
import json
import hmac
import time
import base64
import hashlib
import secrets
from typing import Optional
from fastapi import Depends, HTTPException, Request, status

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_local_env():
    """Loads environment variables from local .env with quote stripping before reading secrets."""
    env_path = os.path.join(BASE_DIR, ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                val = v.strip()
                if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                    val = val[1:-1]
                os.environ.setdefault(k.strip(), val)


load_local_env()

_env_secret = (
    os.getenv("FARELENS_JWT_SECRET")
    or os.getenv("AEROPRICE_JWT_SECRET")
    or os.getenv("JWT_SECRET")
    or ""
).strip()
# Ephemeral cryptographically random fallback prevents known hardcoded secret forgery
JWT_SECRET = _env_secret if len(_env_secret) >= 24 else secrets.token_hex(32)
JWT_EXPIRY_SECONDS = 60 * 60 * 24  # 24 hours


def hash_password(password: str) -> str:
    """Hashes a plaintext password with a random 16-byte salt using PBKDF2-HMAC-SHA256."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verifies a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    try:
        algo, salt, hex_digest = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
        return hmac.compare_digest(dk.hex(), hex_digest)
    except Exception:
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def create_access_token(user_id: int, email: str, full_name: str, role: str) -> str:
    """Issues a signed HS256 JWT token."""
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    now = int(time.time())
    payload_obj = {
        "sub": str(user_id),
        "user_id": user_id,
        "email": email,
        "name": full_name,
        "role": role,
        "iat": now,
        "exp": now + JWT_EXPIRY_SECONDS,
    }
    payload = _b64url_encode(json.dumps(payload_obj, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> Optional[dict]:
    """Validates alg header, HMAC-SHA256 signature, expiry, and live user status in DB."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        if header.get("alg") != "HS256":
            return None

        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None

        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None

        # Validate live role & active status from MongoDB so role updates take immediate effect
        from database.db import get_user_by_id
        live_user = get_user_by_id(int(payload["user_id"]))
        if not live_user or not getattr(live_user, "is_active", True):
            return None
        payload["role"] = live_user.role
        payload["name"] = live_user.full_name
        return payload
    except Exception:
        return None


def get_optional_user(request: Request) -> Optional[dict]:
    """Extracts the authenticated user from the Authorization Bearer header if present."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None
    token = auth_header[7:].strip()
    if not token:
        return None
    return decode_access_token(token)


def require_user(user: Optional[dict] = Depends(get_optional_user)) -> dict:
    """Requires any authenticated active stakeholder (Traveler, Analyst, or Admin)."""
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in to perform this action.",
        )
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    """Requires Admin role for RBAC-protected management routes."""
    if user.get("role") != "Admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required to access this operation.",
        )
    return user
