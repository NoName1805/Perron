# Security policy

Perron is a small, self-hosted service that holds one thing worth protecting:
the ability to render and reconfigure someone's departure board. It is designed
to be exposed on the public internet behind a TLS proxy, so please treat it as
a real target.

## Reporting a vulnerability

Use GitHub's **private vulnerability reporting**
(Security → "Report a vulnerability") on the repository. Please do not open a
public issue for anything that could be exploited.

Useful in a report:

* affected version (in `/health`) and deployment shape (behind a proxy or not)
* the request(s) that trigger it — a `curl` line is perfect
* whether a device token or an account is required

Expect an answer within a week. This is a hobby project: there is no bug bounty,
but you will be credited in `docs/AUDIT.md` if you want.

## Supported versions

Only `main` is supported. Fixes land there; there are no backport branches.

## What the design already assumes

See `docs/SECURITY.md` for the model and `docs/AUDIT.md` for the findings that
were fixed and the ones accepted. Two invariants are easy to break when
deploying:

* `uvicorn --workers 1` — sessions, throttles, nonce cache and the plan sweeper
  are in-process
* `PERRON_DEVICE_SIGNING=required`, `PERRON_TRUST_PROXY=1`,
  `PERRON_SECURE_COOKIES=1`, `PERRON_ALLOW_ANON_FRAMES=0` in production
