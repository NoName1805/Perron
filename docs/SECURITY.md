# Security model

What protects what. Findings and evidence live in `docs/AUDIT.md`; this file is
the design, not the audit log.

## Accounts

* **Invite-only.** `/setup` creates the first admin and then refuses forever
  (redirects to `/login`). Everyone else needs an invite code (12 chars, 59 bits),
  created by an admin on `/invites`, valid for `PERRON_INVITE_TTL_HOURS` (72 h),
  single use.
* **Passwords**: Argon2id, 3 iterations, 64 MiB, 2 lanes, 32-byte hash.
  Policy is length-based: **≥ 12 characters** plus a tiny blocklist.
* **Roles**: `admin | user`. Admins invite and see all accounts; users see only
  their own boards and plans. Ownership is enforced in the queries.

## Browser sessions

* Opaque 32-byte token in an `HttpOnly`, `SameSite=Lax` cookie; the database
  stores only its SHA-256, so a dump contains no usable cookie and logout is a
  real `DELETE`.
* **7 days idle, 30 days absolute** (`PERRON_SESSION_IDLE_HOURS`,
  `PERRON_SESSION_ABSOLUTE_DAYS`). A closed laptop does not stay logged in
  forever.
* `PERRON_SECURE_COOKIES=1` in production → `Secure` + HSTS.
* **CSRF**: a per-session token in a hidden field (injected by
  `static/app.js`) and in `X-CSRF-Token` for HTMX. A same-origin
  `Origin`/`Referer` is accepted as an equivalent proof, but only against
  `PERRON_ALLOWED_HOSTS` — `TrustedHostMiddleware` rejects a spoofed `Host`
  before routing, which is what makes that comparison meaningful.
* **Login throttling**: 5 failures / 15 min per `(ip, email)`, then 15 min
  lockout. `X-Forwarded-For` is only trusted with `PERRON_TRUST_PROXY=1`.
* **Redirects**: `next=` accepts only local paths (`safe_next`).

## Devices

Two independent factors: a **bearer token** and an **HMAC signature**.

* Pairing: `POST /api/v1/device/enroll` mints an 8-character code (40 bits, no
  `O/0/I/1` — read off an e-paper) valid 15 minutes. The device polls
  (`POST /api/v1/device/enroll/poll`, token in the **body**); the user types the
  code at `/enroll`. Claiming is throttled to 10 tries / 15 min per user.
* On claim the server mints a 24-byte token (`p_…`), stores only its hash, and
  keeps the raw value until the device polls **once**; that column is cleared
  afterwards. The UI shows only the 8-char prefix.
* Every device request is signed:

  ```
  key       = sha256("perron-device-key|" + token)
  canonical = METHOD \n PATH \n QUERY \n TIME \n NONCE \n sha256(body)
  header    = X-Perron-Signature: HMAC-SHA256(key, canonical)
  ```

  plus `X-Perron-Time` (skew ≤ 300 s) and `X-Perron-Nonce` (accepted once per
  600 s, bounded per-device cache). The signature covers the body, so tampering
  or replay fails. `PERRON_DEVICE_SIGNING=required` in production; `optional` is
  a migration aid, `off` never checks.
* `rotate` (now "re-pair") resets the device to `pending`, clears the token,
  and preserves ownership and config; `revoke` clears the token and flips the
  device to `revoked`; `remove` detaches the device from the account
  (`user_id=NULL`, state `pending`) while keeping config; all are audited.
  Re-enrolling a claimed device is refused — but after rotate or remove the
  device is no longer `claimed`, so re-enrollment works.
* Device endpoints are rate limited: 60/min per token, 10/min per IP for enroll.
* **Frames are default-deny.** `PERRON_ALLOW_ANON_FRAMES=1` exists only for the
  file-page dev preview.

## Transport & headers

`TrustedHostMiddleware` + `CSP` (`script-src 'self'`, `frame-ancestors 'none'`,
`form-action 'self'`), `nosniff`, `no-referrer`, `X-Frame-Options: DENY`,
`Permissions-Policy`, `Cross-Origin-*-Policy`, `Cache-Control: no-store` on HTML
and JSON, HSTS when TLS is on. No CORS middleware: cross-origin JS cannot read
authenticated responses.

## Audit

`audit_log` records logins (success and failure), signup, device claim, token
rotation, revoke — actor, target, IP, small JSON meta. It is append-only (no UI
deletes rows) and currently has no retention job (A-14 in the audit).

## Deliberately not in v1

* TOTP / 2FA (column reserved).
* Password reset by email (no mailer): an admin deletes and re-invites.
* Encryption at rest beyond SQLite/Postgres defaults; TLS terminates at HAProxy.
* Signed OTA updates (the manifest stub exists, verification lands with OTA).

## Deployment invariants

* `uvicorn --workers 1` — sessions, throttles, nonce cache and sweeper are
  in-process.
* `PERRON_DEVICE_SIGNING=required`, `PERRON_TRUST_PROXY=1`,
  `PERRON_SECURE_COOKIES=1`, `PERRON_ALLOW_ANON_FRAMES=0` in production.
* `PERRON_ALLOWED_HOSTS` must contain the public name (it defaults from
  `PERRON_BASE_URL`).
* The firmware build fails until the ISRG Root X1 certificate is pasted into
  `firmware/src/certs.cpp` — that is the TLS pin.
