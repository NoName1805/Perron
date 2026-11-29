"""HTTP hardening applied to every response.

* `TrustedHostMiddleware` — a spoofed `Host` is rejected before it reaches a
  handler (this is what makes the CSRF origin check trustworthy).
* security headers — CSP without inline scripts, HSTS when serving over TLS,
  `nosniff`, `no-referrer`, framing denied, no ambient permissions.
* `Cache-Control: no-store` on HTML and API responses, so a shared browser or
  proxy never serves someone else's board config.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import allowed_hosts, settings

CSP = (
    "default-src 'self'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "  # templates use style="" attributes
    "script-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'"
)


def install(app: FastAPI) -> None:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(allowed_hosts()))

    @app.middleware("http")
    async def harden(request: Request, call_next):
        response = await call_next(request)

        headers = response.headers
        # the stack should not advertise itself; uvicorn adds this by default
        if "server" in headers:
            del headers["server"]
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")

        content_type = headers.get("content-type", "")
        if content_type.startswith("text/html") or content_type.startswith("application/json"):
            headers.setdefault("Content-Security-Policy", CSP)
            headers.setdefault("Cache-Control", "no-store")

        if settings().secure_cookies:
            headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )

        return response


__all__ = ["CSP", "install"]
