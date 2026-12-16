# Remote Desktop

[![ci](https://github.com/LifeAyush/remote-desktop/actions/workflows/ci.yml/badge.svg)](https://github.com/LifeAyush/remote-desktop/actions/workflows/ci.yml)

A web console for one Docker host. It shows live CPU, memory and processes, manages containers, follows their logs, and opens a real shell inside any running container except its own, from the browser.

React + MUI frontend, FastAPI backend on the Docker socket, nginx in front. One `docker compose up` runs it.

## What it does

- **Monitoring.** Host CPU (user, system, idle), memory, load and uptime every 2 s, with a rolling chart. The process list shows top processes by CPU, can be sorted and filtered, and is split into host and in-container processes. With Docker Desktop, "host" means Docker's Linux VM, not your Mac or PC.
- **Containers.** Every container on the host, with live CPU and memory, refreshed every 3 s. You can start, stop, restart, kill and remove containers. Kill and remove ask for confirmation first. The last 500 log lines can be followed (refreshed every 3 s), copied or downloaded.
- **New container.** Pick a local image or pull one, then set the name, CPU and memory limits, command, environment variables and published ports. Review before anything starts.
- **Terminal.** An `xterm.js` session over a WebSocket into `docker exec` with a real TTY: bash if the image has it, otherwise sh. Images without a shell cannot be opened. Closing the tab ends the shell, though a full-screen program such as `vim` may keep running in the container. Resizing works.

## Safety

Anything that can reach the Docker socket is root on the host, so this console is built as a single-operator tool and kept small.

### Safety model

**Assumed.** One trusted operator (or a small team sharing one token), reaching the console over localhost, a VPN or an SSH tunnel. The token is a shared secret, long and random, and the host running Docker is not already compromised.

| Control | What it protects against |
| --- | --- |
| **Token on every call.** Every API call needs `Authorization: Bearer <API_TOKEN>`. The terminal sends it in its first WebSocket frame, never in the URL, so it stays out of access logs. The browser keeps it in `sessionStorage`. The one exception is `/health`, which only returns `{"status": "ok"}`. | Anyone who can reach the port but doesn't hold the token. |
| **Rate-limited failed auth.** After `AUTH_MAX_FAILURES` failed attempts (default 5) from one client IP inside `AUTH_FAILURE_WINDOW` seconds (default 60), that IP gets `429` with `Retry-After` (WebSocket close code `4429`) until the oldest failure ages out. API and terminal share one budget. Only wrong tokens count: successful requests are never limited, and requests without a token are refused but not counted, so another web page cannot lock you out. While blocked, even the correct token is refused. `AUTH_MAX_FAILURES=0` turns it off. | Online guessing of the token. |
| **Nothing exposed beyond localhost.** The backend is not published. Only nginx is, on `127.0.0.1:8080`. Ports you publish for new containers also bind to `127.0.0.1`. | Reaching the console, or a container you started, from the network. |
| **Terminals only from the console's own page.** The WebSocket handshake is refused (close code `4403`) if the browser's `Origin` is neither the console itself nor listed in `ALLOWED_ORIGINS`. | Another site you have open talking to the terminal. |
| **The stack protects itself.** Its own containers carry `rdc.protected=true`, and the API refuses to stop, kill, restart or remove them, or to open a terminal in them. | Locking yourself out, taking the console down by mistake, or reading `API_TOKEN` from the backend's environment. |
| **Environment values stay on the server.** The API returns variable names only, never their values, and validation errors do not repeat what was sent. A terminal or a container's own logs can still show them. | Secrets leaking through the API, the browser or a screenshot. |
| **Validated input.** Container names, image references, environment variable names and port ranges are checked before Docker sees them. | Malformed or malicious values reaching the Docker API. |
| **Audit trail.** Every create, start, stop, restart, kill, remove, terminal open/close and wrong token is recorded (see [Audit log](#audit-log)). | Not knowing who did what, or that someone is guessing. |

**Out of scope.**

- Multiple users, roles or per-user permissions: there is one token.
- A compromised token. Anyone holding it can open a shell in any non-protected container, and if one of those mounts the Docker socket or is privileged, that is root on the host. Rotate it by changing `API_TOKEN` and restarting.
- Defending a host that is already compromised, or the Docker daemon itself.
- TLS. Terminate it in your VPN, tunnel or reverse proxy.
- Distributed brute force. The limit is per IP and held in memory, so a restart clears it.
- Per-client limits behind the bundled nginx: the backend sees nginx's address, so all browsers share one failure budget, and a burst of bad attempts locks everyone out for the window. Forward the real client IP if you need them told apart.
- The terminal itself: a shell in a container can do whatever that container can.

These claims are checked by [backend/tests/test_safety.py](backend/tests/test_safety.py) and [backend/tests/test_ratelimit.py](backend/tests/test_ratelimit.py), which run without a Docker daemon (the demo runtime, plus a fake Docker client for the protected-container and localhost-binding checks).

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
- Reads (list, inspect, logs) are not audited. Requests without a token, and requests refused with `429`, are not logged, so an attacker can't grow the log.

Tests: [backend/tests/test_audit.py](backend/tests/test_audit.py).

## Run it

```bash
export API_TOKEN=$(openssl rand -hex 24)
docker compose up --build
```

Open http://localhost:8080 and paste the token.

Optional settings, read from the environment or a `.env` file next to `docker-compose.yml`: `PORT` (default 8080), `AUTH_MAX_FAILURES`, `AUTH_FAILURE_WINDOW`, `AUDIT_LOG_PATH`, and `ALLOWED_ORIGINS` (a JSON list, only needed if another origin serves the UI).

`RUNTIME=demo docker compose up --build` swaps the Docker engine for an in-memory set of fake containers. The header shows a `demo` badge, and the demo terminal is a small stub shell.

### Develop

```bash
# backend, on :8000 (Python 3.11 or newer)
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
API_TOKEN=dev-token-123 RUNTIME=demo uvicorn app.main:app --reload   # or RUNTIME=docker
pytest

# frontend, on :3000; /api and /ws are proxied to :8000
cd frontend
npm ci
npm start
npx react-scripts test
```

## Layout

```text
backend/
  app/main.py                  FastAPI app, error mapping
  app/routes/api.py            REST: metrics, containers, logs, images
  app/routes/terminal.py       WebSocket shell bridge
  app/runtime/base.py          ContainerRuntime interface
  app/runtime/docker_runtime.py  Docker SDK implementation, background stats sampler
  app/runtime/demo.py          in-memory runtime for tests and demos
  app/ratelimit.py             limit on wrong tokens per client
  app/audit.py                 JSON-lines audit log of destructive actions
  app/metrics.py               psutil host metrics
frontend/
  src/pages/                   Monitoring, Containers, New Container, Terminal, Login
  src/utils/api.js             API client and polling hook
  nginx.conf                   static files plus /api and /ws proxy
docker-compose.yml
```

## API

| Method | Path | |
|---|---|---|
| GET | `/api/session` | runtime and Docker host name, used to check a token |
| GET | `/api/metrics/system` | CPU, memory, load, uptime |
| GET | `/api/metrics/processes` | top processes |
| GET, POST | `/api/tasks` | list containers, create and start one |
| GET, DELETE | `/api/tasks/{id}` | inspect, remove |
| POST | `/api/tasks/{id}/{start\|stop\|restart\|kill}` | lifecycle |
| GET | `/api/tasks/{id}/logs?tail=500` | recent logs with timestamps |
| GET | `/api/audit?limit=100` | latest audit entries, newest first |
| GET | `/api/images` | tagged local images |
| POST | `/api/images/pull` | `{"ref": "nginx:1.27-alpine"}` |
| WS | `/ws/terminal/{id}` | `{"type":"auth"}`, then `input` and `resize` frames |

Errors come back as `{"detail": "..."}` with 400, 401, 404, 409, 422 (invalid input) or 429 (too many wrong tokens).

## Credits

Aniket Mohanty (Cole-Randolph) worked on the original frontend integration.

## License

MIT

---

Building something similar, or stuck on Docker tooling or WebSocket terminals? Happy to dig in with you: [grab 30 min](https://cal.com/ayush-patil-s2zg3v/30min).
