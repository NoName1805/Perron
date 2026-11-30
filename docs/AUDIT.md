# Security & correctness audit — 2026-11-20

Scope: the whole repository while the hardware and the print are pending.
Method: manual review of every route, model and template; threat-modelling of the
device API; `pytest` (124 tests, 27 of them new here); `ruff`; `pip-audit`;
a compiled firmware build.

Everything below is either **fixed with a test** or listed as an **accepted
risk**. Nothing is "probably fine".

## Findings

| ID | Sev | Area | Finding | Status |
| --- | --- | --- | --- | --- |
| A-01 | High | web auth | open redirect: `?next=https://evil.example` after login | fixed — `safe_next()` |
| A-02 | High | web auth | CSRF origin compared against the *request's own* `Host` header, i.e. spoofable | fixed — `TrustedHostMiddleware` + allow-list |
| A-03 | High | device API | `/device/frame` served file pages anonymously by default | fixed — default deny |
| A-04 | High | device API | no replay protection; a captured request stayed valid | fixed — HMAC + nonce + skew |
| A-05 | Med | web auth | password policy was 10 chars although the checklist said 12 | fixed — 12 + UI text |
| A-06 | Med | sessions | one 14-day TTL, no idle timeout; an abandoned cookie lived on | fixed — 7 d idle, 30 d absolute |
| A-07 | Med | rate limit | `X-Forwarded-For` trusted unconditionally → rate-limit bypass | fixed — `PERRON_TRUST_PROXY` |
| A-08 | Med | headers | no CSP, no `nosniff`, no framing policy; inline script blocked a strict CSP | fixed — middleware + `static/app.js` |
| A-09 | Med | pairing | claim endpoint had no throttle; `attempts` column never used | fixed — 10 tries / 15 min per user |
| A-10 | Low | device API | poll token in the query string (HAProxy logs every URL) | fixed — POST body |
| A-11 | Low | health | `/health` exposed source status and DB driver publicly | gated by `PERRON_HEALTH_DETAIL` |
| A-12 | Info | ops | in-process sessions/limiter/sweeper require `--workers 1` | documented in `DEPLOY.md` |
| A-13 | Info | backups | dumps are unencrypted and on the same host | documented, off-site deferred |
| A-14 | Info | audit | `audit_log` has no retention job | fixed — `RetentionJob` (90 d, sweeper) + `tests/test_m2b_features.py::test_retention_removes_old_rows` |
| A-15 | Info | web | `/api/pages` + `/preview.png` expose the *file* pages (dev fixture, no device data) | accepted |
| A-16 | Info | auth | no 2FA, no self-service password reset | accepted for v1 |
| A-17 | Info | cookie | not `__Host-` prefixed (incompatible with plain-HTTP dev) | accepted |
| A-18 | Info | firmware | SPI pins still unverified on real hardware | open (T-070/071) |

## What was fixed, and how it is proven

### A-01 open redirect
`next` came straight from a form field into `RedirectResponse`. Any page could
bounce a freshly logged-in user to an attacker's domain (good for credential
phishing via "log in again"). `safe_next()` now accepts only a single leading
`/`, rejects `//`, and rejects anything with a scheme.
Tests: `test_login_next_cannot_leave_the_site` (4 payloads), `test_login_next_still_honours_local_paths`.

### A-02 CSRF origin check trusted the wrong host
The fallback compared `Origin` to `request.headers["host"]`. With a vhost that
accepts any Host (or a misconfigured proxy) an attacker sends
`Host: evil.example, Origin: http://evil.example` and the check passes.
Now: `TrustedHostMiddleware` rejects unknown Hosts before routing, and the origin
must appear in `PERRON_ALLOWED_HOSTS` (derived from `PERRON_BASE_URL`).
Tests: `test_host_header_spoof_is_rejected`, `test_cross_origin_form_post_is_rejected`,
`test_same_origin_form_post_is_accepted`, `test_csrf_token_from_the_page_works`.

### A-03 device frames were public
`allow_anon_frames` defaulted to `True`, so anyone who found the URL could read
a board's rendered frame — including its plan band ("Zahnarzt 18:40").
Now default `False`; the file-page dev preview is opt-in.
Tests: `test_frames_are_denied_by_default`, `test_anonymous_frames_are_opt_in`.

### A-04 device request signing (the "key on every device")
The bearer token identified the board, but a request captured once (proxy log,
TLS inspection, stolen token) stayed valid for the token's lifetime.
Every device request now carries:

```
X-Perron-Time:      1758375000
X-Perron-Nonce:     12 random bytes, hex
X-Perron-Signature: HMAC-SHA256(key, METHOD \n PATH \n QUERY \n TIME \n NONCE \n sha256(body))
key = sha256("perron-device-key|" + token)
```

* clock skew > 300 s → rejected
* nonce reused within 600 s → rejected (bounded per-device cache)
* signature binds the **body**, so a tampered heartbeat fails
* the key is derived from the token, so no extra secret to distribute
* `PERRON_DEVICE_SIGNING=required` in production (`optional`/`off` exist for
  migration and bench work only)

Tests: `test_signature_required_rejects_bare_token`, `..._replay_is_rejected`,
`..._rejects_stale_timestamp`, `..._rejects_wrong_key`,
`test_signature_covers_the_query_string`, `test_signed_heartbeat_covers_the_body`,
`test_optional_mode_accepts_bare_token`, `test_nonce_cache_is_per_device_and_bounded`.
Firmware implements the same canonical string in `firmware/src/api.cpp` and
compiles (30.9 % RAM / 14.7 % flash).

### A-05 password policy
Minimum is now 12 characters (Argon2id, 64 MiB, t=3). The UI said 10 — worse
than the policy. Tests: `test_eleven_character_password_is_rejected`,
`test_twelve_character_password_is_accepted`.

### A-06 idle sessions
A cookie alone kept a session alive for 14 days. Now `last_seen_at` drives a
7-day idle timeout with a 30-day absolute cap, both configurable.
Test: `test_idle_session_expires`.

### A-07 proxy header spoofing
`client_ip()` used `X-Forwarded-For` even when the app was directly exposed,
which let a client choose its own throttle bucket. Now only with
`PERRON_TRUST_PROXY=1`. Test: `test_forwarded_for_is_ignored_without_trust_proxy`.

### A-08 headers / CSP
`/health`, HTML and JSON responses now carry `CSP` (`script-src 'self'`,
`frame-ancestors 'none'`, `form-action 'self'`), `nosniff`, `no-referrer`,
`X-Frame-Options: DENY`, `Permissions-Policy`, `Cross-Origin-*-Policy`,
`Cache-Control: no-store`, and HSTS when `PERRON_SECURE_COOKIES=1`. The inline
CSRF script moved to `app/static/app.js`; no `'unsafe-inline'` in `script-src`.
Tests: `test_security_headers_on_html_and_json`, `test_no_hsts_without_tls_and_hsts_with_it`.

### A-09 pairing-code guessing
40 bits is not brute-forceable, but nothing stopped a scripted attempt. The claim
endpoint now allows 10 tries per 15 minutes per user (in addition to the 10/min
per IP on `enroll`). Tests: `test_pairing_code_guessing_is_throttled`,
`test_enrollment_endpoint_refuses_after_ten_attempts`.

### A-10 tokens in URLs
`GET /device/enroll/poll?token=…` put a secret into every access log. The
endpoint is now `POST` with a JSON body, in server **and** firmware.
Tests: `test_poll_token_is_not_accepted_in_the_query_string`, plus all enrollment
tests updated to the POST form.

## Verified as already sound

* Argon2id (`t=3, m=64 MiB, p=2`); password hashes never leave the DB.
* Session cookies: opaque 32-byte token, `HttpOnly`, `SameSite=Lax`, SHA-256 at
  rest, real revocation on logout; no token reuse after login.
* Device tokens: 24 bytes, stored as SHA-256 only, prefix shown in the UI,
  rotate (re-pair)/revoke/remove audited; re-enrolling a claimed device is
  refused — but after rotate or remove the device is `pending`, so re-enrollment works.
* Enrollment codes: 8 chars from a 32-char alphabet (no `O/0/I/1`), 15 min,
  single use, token delivered exactly once.
* Ownership enforced in queries (`Device.user_id == user.id`), not in templates.
* Jinja2 autoescape on; no `|safe`; no user HTML is rendered.
* SQLAlchemy ORM only; no string-built SQL.
* No CORS middleware → browsers cannot read authenticated responses cross-origin.
* `pip-audit` over the installed set: **no known vulnerabilities**.
* Live proof against a running server with `PERRON_DEVICE_SIGNING=required`:
  signed GET → 200 / 26 928 bytes, replay → 401, unsigned → 401,
  wrong-query signature → 401, `Host: evil.example` → 400, anonymous frame → 401.
* Firmware: certificate pinning is a *build-time* guard (empty pin = failed
  build), no `setInsecure` outside explicit dev builds.

## Accepted risks (documented, deliberate)

1. **Single worker.** Sessions, throttles, nonce cache and the plan sweeper are
   in-process. `DEPLOY.md` pins `uvicorn --workers 1`; scaling out needs Redis
   first.
2. **No 2FA / no email reset.** Two users, invites only; an admin can delete and
   re-invite.
3. **Backups unencrypted on the same host.** Restore procedure is documented and
   must be tested; off-site is deferred to PBS (D18).
4. **`/api/pages` and `/preview.png`** render the *file-based* demo pages. No
   device config, no plans, no user data. Kept for dev ergonomics.
5. **Firmware pins unverified.** `config.h` marks them; the bring-up checklist
   in `firmware/README.md` is the gate.

## Open items before going public

- [x] run `deploy/install.sh` on `perron-host`, set `PERRON_DEVICE_SIGNING=required`,
      `PERRON_TRUST_PROXY=1`, `PERRON_SECURE_COOKIES=1`, `PERRON_ALLOW_ANON_FRAMES=0`
      — live 2026-11-24
- [x] HAProxy vhost with TLS + the Host allow-list matching `board.example.org`
      — live; **the health monitor must send `Host: board.example.org`** (Known Issues 14)
- [x] restore test from a real `pg_dump` — 2026-11-24: dumped live (29 kB), restored
      into `perron_restore_test`, every table count matched (users 2, devices 1,
      sessions, audit_log 23, passkeys), scratch DB dropped
- [x] hardware bring-up: pins, panel, pairing, frame paint (unit 01, 2026-11-24);
      ⏳ sleep current not measured, battery divider uncalibrated
- [x] retention job for `audit_log` and `plan_events` (`RetentionJob`, 90 d)

## Re-running the audit

```bash
.venv/bin/python -m pytest tests -q          # the full suite, no network
.venv/bin/python -m pytest tests/test_hardening.py -q   # the security checks above
.venv/bin/ruff check app tests migrations
.venv/bin/pip-audit -r <(.venv/bin/pip freeze)
cd firmware && pio run                       # fails until certs.cpp is filled
```
