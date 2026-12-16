# Remote Desktop

A web console for one Docker host: live CPU and memory, container management, logs and a terminal, from one page.

Despite the name, it does not share a screen. It controls the containers on a machine.

It started in May 2025 as a hackathon project, and our team won the Anakin company hackathon with it.

**This console has access to the Docker socket, which is effectively root on the host.** Treat its token like a root password. It is built for one trusted person and is only published on `127.0.0.1` by default. Read [Safety](#safety) before you run it anywhere else.

**Status: [v1.0.0](https://github.com/LifeAyush/remote-desktop/releases/tag/v1.0.0).** It has one shared token and no user accounts. If you need several users or several hosts, look at [Portainer](https://github.com/portainer/portainer).

![The Containers page in demo mode: five containers with status, uptime, CPU, memory and action buttons. The buttons that could stop or open the console's own container are greyed out.](docs/images/containers-demo.png)

*Demo mode, with made-up containers.*

## Try it

You need Docker with Compose. Demo mode replaces Docker with a few fake containers, so nothing you click can touch your real ones:

```bash
git clone https://github.com/LifeAyush/remote-desktop
cd remote-desktop
export API_TOKEN=$(openssl rand -hex 24)
RUNTIME=demo docker compose up --build -d --wait
echo $API_TOKEN
```

Open http://localhost:8080 and paste the token. The same API works from the shell. Without the token, then with it:

```bash
curl -s http://localhost:8080/api/session; echo
curl -s -H "Authorization: Bearer $API_TOKEN" http://localhost:8080/api/session; echo
```

```text
{"detail":"missing or invalid token"}
{"runtime":"demo","host":"ad1c9b3903dd"}
```

Now ask it to stop its own backend:

```bash
curl -s -X POST -H "Authorization: Bearer $API_TOKEN" http://localhost:8080/api/tasks/rdc-backend/stop; echo
```

```text
{"detail":"rdc-backend is part of this stack and cannot be stopped from the UI"}
```

To manage your real containers, restart it without demo mode, in the same shell:

```bash
docker compose down
docker compose up --build -d --wait
```

From here on, Stop, Kill and Remove act on real containers. Run `docker compose down` when you are done.

## What it does

- **Monitoring:** CPU, memory, load and the busiest processes, every 2 seconds.
- **Containers:** start, stop, restart, kill, remove and create them, and pull images. Kill and Remove ask first.
- **Logs:** the last 500 lines, refreshed every 3 seconds. You can copy or download them.
- **Terminal:** a real TTY in any running container except the console's own, with bash if the image has it, otherwise sh.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.svg">
  <img src="docs/images/how-it-works-light.svg" alt="The browser talks to nginx on localhost, nginx passes API and terminal traffic to the backend, and the backend checks the token before it uses the Docker socket">
</picture>

nginx serves the React page and passes API and terminal traffic to a FastAPI backend, which is not published. The backend checks the token, refuses changes to the console's own containers, and passes everything else on to Docker.

A terminal is a WebSocket joined to a `docker exec` session. The token goes in the first message, not in the URL, so it stays out of access logs.

## What testing showed

Three problems turned up while checking the code before v1.0.0. All are fixed and covered by tests.

### The terminal could open inside the console itself

The console refused to stop or remove its own containers, but it would still open a shell in them. A shell in the backend shows the API token and reaches the Docker socket, so it got around both refusals.

Terminals now go through the same check as Stop and Remove. ([fix](https://github.com/LifeAyush/remote-desktop/commit/bfb70b4))

### Opening connections early got round the guess limit

Five wrong tokens in a minute should block a client. With 30 terminal connections opened first, 29 wrong guesses were all checked, and the right token still worked on the last one.

The limit was checked when a connection opened, but not when its token arrived. It is now checked at both points. ([fix](https://github.com/LifeAyush/remote-desktop/commit/bfb70b4))

### Closed tabs left shells running

After a browser tab closed, its shell was still running in the container, as root in the test. Docker does not end an `exec` session when the connection drops, so every closed tab could leave one behind.

The backend now sends Ctrl-C and then Ctrl-D before it disconnects. That ends a waiting shell or a simple command. It does not end a full-screen program such as `vim`. ([fix](https://github.com/LifeAyush/remote-desktop/commit/42ddd1e))

## Safety

- **The token is the only lock.** Anyone who has it can open a shell in your containers, and a container that is privileged or mounts the Docker socket gives them the host.
- **Keep it on localhost.** There is no built-in TLS. To reach it from elsewhere, use a VPN or an SSH tunnel.
- **Wrong guesses are limited**, to 5 a minute by default. All browsers behind the bundled nginx share that limit.
- **Environment values are not shown**, only their names. A terminal or a container's logs can still reveal them.
- **Changes are logged.** Container changes, terminals and wrong tokens go to an audit log. Image pulls do not.

[docs/safety.md](docs/safety.md) has the full safety model and the audit log format.

## Limitations

- **One host and one shared token**, with no accounts or roles. The audit log cannot tell people apart.
- **Logs are polled, not streamed.**
- **Images without a shell** cannot be opened in a terminal.
- **On Docker Desktop, host metrics describe Docker's Linux VM**, not your Mac or PC.
- **Not tested by hand on a Linux host.** CI starts it on Linux and runs a short smoke test.
- **The React build tools are old.** At v1.0.0, `npm audit` listed 97 advisories, from `react-scripts` and other build packages.

## Tests and code

With Python 3.11 or later, from the repository root:

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

The tests need no Docker: they use demo mode and a fake Docker client. To read the code, start with [`docker_runtime.py`](backend/app/runtime/docker_runtime.py), then [`terminal.py`](backend/app/routes/terminal.py) and [`auth.py`](backend/app/auth.py).

[docs/reference.md](docs/reference.md) covers settings, the API and running the frontend for development.

## Credits

Aniket Mohanty ([Cole-Randolph](https://github.com/Cole-Randolph)) worked on the original frontend integration.

Questions about this project? [Book 30 minutes](https://cal.com/ayush-patil-s2zg3v/30min).

## License

[MIT](LICENSE)
