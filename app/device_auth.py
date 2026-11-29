"""Device request authentication: bearer token **and** an HMAC signature.

The bearer token identifies the board (stored as SHA-256 server-side). The
signature is what makes a captured request useless: every request carries a
timestamp, a nonce and an HMAC over the method, path, query, timestamp, nonce
and the SHA-256 of the body.

    key       = sha256("perron-device-key|" + <raw token>)          (32 bytes)
    canonical = METHOD "\n" PATH "\n" QUERY "\n" TIME "\n" NONCE "\n" sha256(body)
    header    = X-Perron-Signature: <lowercase hex HMAC-SHA256>

Rules:

* `PERRON_DEVICE_SIGNING=required` → every device request must be signed.
  `optional` accepts a bare bearer token (useful while migrating); `off` never
  checks. Production runs `required`.
* clock skew beyond `PERRON_SIGNATURE_SKEW_S` (300 s) is rejected
* a nonce is accepted once per process for `PERRON_NONCE_TTL_S` (600 s)

Why a nonce cache instead of a counter: the board is asleep 99 % of the time and
has no reliable clock across deep sleep; a counter would need persistence.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import Request

from app.config import settings

_KEYSALT = b"perron-device-key|"


# ------------------------------------------------------------------ helpers
def signing_key(token: str) -> bytes:
    return hashlib.sha256(_KEYSALT + token.encode("utf-8")).digest()


def body_digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def canonical(method: str, path: str, query: str, ts: str, nonce: str, body: bytes) -> str:
    return "\n".join([method.upper(), path, query, ts, nonce, body_digest(body)])


def sign(token: str, method: str, path: str, query: str, ts: str, nonce: str,
         body: bytes = b"") -> str:
    message = canonical(method, path, query, ts, nonce, body).encode("utf-8")
    return hmac.new(signing_key(token), message, hashlib.sha256).hexdigest()


# ------------------------------------------------------------- nonce cache
class NonceCache:
    """Accepted nonces per device. Bounded, pruned on every insert."""

    def __init__(self, ttl_s: int = 600, per_device: int = 64) -> None:
        self.ttl_s = ttl_s
        self.per_device = per_device
        self._seen: dict[str, deque[tuple[str, float]]] = {}
        self._lock = threading.Lock()

    def accept(self, device_id: str, nonce: str) -> bool:
        now = time.monotonic()
        with self._lock:
            entries = self._seen.setdefault(device_id, deque())
            while entries and now - entries[0][1] > self.ttl_s:
                entries.popleft()
            if any(n == nonce for n, _ in entries):
                return False
            entries.append((nonce, now))
            while len(entries) > self.per_device:
                entries.popleft()
            return True

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


nonces = NonceCache()


# ------------------------------------------------------------------ errors
class SignatureError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


def _split(request: Request) -> tuple[str, str]:
    parts = urlsplit(str(request.url))
    return parts.path, parts.query


async def verify(request: Request, device_id: str, raw_token: str) -> None:
    """Raise SignatureError when the request is not acceptable."""
    mode = settings().device_signing.lower()
    ts = request.headers.get("x-perron-time", "")
    nonce = request.headers.get("x-perron-nonce", "")
    signature = request.headers.get("x-perron-signature", "")

    if mode == "off":
        return
    if not signature:
        if mode == "required":
            raise SignatureError("signature_missing", "X-Perron-Signature required")
        return

    if not ts.isdigit() or not nonce or len(nonce) < 8:
        raise SignatureError("signature_malformed", "timestamp/nonce missing")

    skew = abs(time.time() - int(ts))
    if skew > settings().signature_skew_s:
        raise SignatureError("signature_stale", f"clock skew {int(skew)} s")

    path, query = _split(request)
    body = await request.body()
    expected = sign(raw_token, request.method, path, query, ts, nonce, body)
    if not hmac.compare_digest(expected, signature.lower()):
        raise SignatureError("signature_invalid", "signature does not match")

    if not nonces.accept(device_id, nonce):
        raise SignatureError("signature_replayed", "nonce already used")


__all__ = [
    "NonceCache",
    "SignatureError",
    "body_digest",
    "canonical",
    "nonces",
    "sign",
    "signing_key",
    "verify",
]
