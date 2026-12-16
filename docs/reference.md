# Configuration, API and development

## Settings

Compose reads these from your shell or from a `.env` file next to `docker-compose.yml`.

| Setting | Default | What it does |
|---|---|---|
| `API_TOKEN` | none, required | The token every API call and terminal needs. At least 8 characters; use a long random one. |
| `PORT` | `8080` | Port for the web page, on `127.0.0.1`. |
| `RUNTIME` | `docker` | `demo` replaces Docker with a few fake containers. Host metrics stay real. |
| `AUTH_MAX_FAILURES` | `5` | Wrong tokens allowed per client IP before it is blocked. `0` turns the limit off. |
| `AUTH_FAILURE_WINDOW` | `60` | Seconds a wrong token counts for. |
| `AUDIT_LOG_PATH` | empty (stdout) | File for the audit log, inside the backend container. Mount a volume there to keep it. |
| `ALLOWED_ORIGINS` | `[]` | JSON list of other origins that may call the API or open a terminal. |

The backend also reads these, but `docker-compose.yml` does not pass them on:

| Setting | Default | What it does |
|---|---|---|
| `PUBLISH_HOST` | `127.0.0.1` | Address that ports of new containers are published on. |
| `STATS_INTERVAL` | `2.0` | Seconds between container CPU and memory samples. |
| `PROCESS_LIMIT` | `60` | Number of processes in the list. |

Outside Compose, `ALLOWED_ORIGINS` defaults to `["http://localhost:3000"]` for the frontend dev server.

## Run it without Docker Compose

Start each block from the repository root, in its own terminal.

The backend, on port 8000, needs Python 3.11 or later. Use `RUNTIME=docker` for real containers:

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
API_TOKEN=dev-token-123 RUNTIME=demo uvicorn app.main:app --reload
```

The frontend, on port 3000, passes `/api` and `/ws` to port 8000:

```bash
cd frontend
npm ci
npm start
```

The tests:

```bash
cd backend && source .venv/bin/activate && pytest
```

```bash
cd frontend && CI=true npm test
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
