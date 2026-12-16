# Safety model and audit log

**Anything that can reach the Docker socket is effectively root on the host.** This console has that access, so it is built for one trusted operator.

## Assumptions

One trusted operator (or a small team sharing one token), reaching the console over localhost, a VPN or an SSH tunnel. The token is a shared secret, long and random, and the host running Docker is not already compromised.

## Controls

| Control | What it protects against |
| --- | --- |
| **Token on every call.** Every API call needs `Authorization: Bearer <API_TOKEN>`. The terminal sends it in its first WebSocket frame, never in the URL, so it stays out of access logs. The browser keeps it in `sessionStorage`. The one exception is `/health`, which only returns `{"status": "ok"}`. | Anyone who can reach the port but doesn't hold the token. |
| **Rate-limited failed auth.** After `AUTH_MAX_FAILURES` failed attempts (default 5) from one client IP inside `AUTH_FAILURE_WINDOW` seconds (default 60), that IP gets `429` with `Retry-After` (WebSocket close code `4429`) until the oldest failure ages out. API and terminal share one budget. Only wrong tokens count: successful requests are never limited, and requests without a token are refused but not counted, so another web page cannot lock you out. While blocked, even the correct token is refused. `AUTH_MAX_FAILURES=0` turns it off. | Online guessing of the token. |
| **Nothing exposed beyond localhost.** The backend is not published. Only nginx is, on `127.0.0.1:8080`. Ports you publish for new containers also bind to `127.0.0.1`. | Reaching the console, or a container you started, from the network. |
| **Terminals only from the console's own page.** The WebSocket handshake is refused (close code `4403`) if the browser's `Origin` is neither the console itself nor listed in `ALLOWED_ORIGINS`. | Another site you have open talking to the terminal. |
| **The stack protects itself.** Its own containers carry `rdc.protected=true`, and the API refuses to stop, kill, restart or remove them, or to open a terminal in them. | Locking yourself out, taking the console down by mistake, or reading `API_TOKEN` from the backend's environment. |
| **Environment values stay on the server.** The API returns variable names only, never their values, and validation errors do not repeat what was sent. A terminal or a container's own logs can still show them. | Secrets leaking through the API, the browser or a screenshot. |
| **Validated input.** Container names, image references, environment variable names and port ranges are checked before Docker sees them. | Malformed or malicious values reaching the Docker API. |
| **Audit trail.** Every create, start, stop, restart, kill, remove, terminal open/close and wrong token is recorded (see [Audit log](#audit-log)). | Not knowing what was done, or that someone is guessing. With one shared token, it cannot tell people apart. |

## Out of scope

- Multiple users, roles or per-user permissions: there is one token.
- A compromised token. Anyone holding it can open a shell in any non-protected container, and if one of those mounts the Docker socket or is privileged, that is root on the host. Rotate it by changing `API_TOKEN` and restarting.
- Defending a host that is already compromised, or the Docker daemon itself.
- TLS. Terminate it in your VPN, tunnel or reverse proxy.
- Distributed brute force. The limit is per IP and held in memory, so a restart clears it.
- Per-client limits behind the bundled nginx: the backend sees nginx's address, so all browsers share one failure budget, and a burst of bad attempts locks everyone out for the window. Forward the real client IP if you need them told apart.
- The terminal itself: a shell in a container can do whatever that container can.

These claims are checked by [backend/tests/test_safety.py](../backend/tests/test_safety.py) and [backend/tests/test_ratelimit.py](../backend/tests/test_ratelimit.py), which run without a Docker daemon (the demo runtime, plus a fake Docker client for the protected-container and localhost-binding checks).

## Audit log

Each destructive or privileged action writes one JSON line:

```json
{"ts": "2026-12-01T09:14:03.221+00:00", "action": "kill", "container": "3f2a9c1b7d10", "outcome": "denied", "client_ip": "172.18.0.4"}
```

- `action`: `create`, `start`, `stop`, `restart`, `kill`, `remove`, `terminal.open`, `terminal.close`, `auth.fail` (a wrong token; `container` is `api` or `terminal:<id>`) and `auth.blocked` (written once, when a client hits the rate limit).
- `container`: the container id from the URL, or the requested name for `create`.
- A wrong token on the terminal writes two lines, `terminal.open` and `auth.fail`.
- `outcome`: `ok`, `denied` (a protected stack container, a wrong token, or a conflict such as killing a stopped container) or `error` (for example, unknown container).
- Only those five fields are written. Tokens and environment values are never passed to the logger.
- Entries go to stdout by default. Set `AUDIT_LOG_PATH=/path/audit.jsonl` to append to a file instead. With Compose that path is inside the backend container, so mount a volume there to keep it.
- `GET /api/audit?limit=100` (token required) returns the newest entries first. It serves the last 1000 entries held in memory, so it is empty after a restart; the file is the durable record.
- Behind the bundled nginx, `client_ip` is nginx's address, not the browser's.
- Reads (list, inspect, logs) and image pulls are not audited. Requests without a token, and requests refused with `429`, are not logged, so an attacker can't grow the log.

Tests: [backend/tests/test_audit.py](../backend/tests/test_audit.py).
