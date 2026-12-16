"""Tests for the claims in the README's Safety section.

Everything here runs against the in-memory demo runtime or a fake Docker client,
so no Docker daemon is needed.
"""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from docker.errors import APIError
from starlette.websockets import WebSocketDisconnect

from app.runtime.base import BadRequest, Conflict, NotFound
from app.config import Settings
from app.routes import api
from app.runtime.docker_runtime import PROTECTED_LABEL, DockerRuntime
from app.schemas import CreateTask
from tests.conftest import AUTH, TOKEN, task_by_name

GOOD = {"name": "ok", "image": "nginx:1.27-alpine"}


def create(client, **patch):
    return client.post("/api/tasks", json={**GOOD, **patch}, headers=AUTH)


# -- token on every call ------------------------------------------------------

# (method, path, body) for every route under /api.
ROUTES = [
    ("get", "/api/session", None),
    ("get", "/api/metrics/system", None),
    ("get", "/api/metrics/processes", None),
    ("get", "/api/tasks", None),
    ("post", "/api/tasks", GOOD),
    ("get", "/api/tasks/abc", None),
    ("delete", "/api/tasks/abc", None),
    ("post", "/api/tasks/abc/stop", None),
    ("get", "/api/tasks/abc/logs", None),
    ("get", "/api/audit", None),
    ("get", "/api/images", None),
    ("post", "/api/images/pull", {"ref": "busybox:1.36"}),
]
BAD_AUTH = [
    {},
    {"Authorization": "Bearer wrong"},
    {"Authorization": "Bearer "},
    {"Authorization": "Basic test-token-123"},
    {"Authorization": "test-token-123"},
]


def test_route_table_is_covered(client):
    """Fails if someone adds an /api route without adding it to ROUTES."""
    api_routes = {(m.lower(), r.path) for r in api.router.routes for m in r.methods - {"HEAD"}}
    templates = {p for _, p in api_routes}
    exercised = {"/api/session", "/api/metrics/system", "/api/metrics/processes", "/api/audit", "/api/tasks", "/api/tasks/{task_id}",
                 "/api/tasks/{task_id}/{action}", "/api/tasks/{task_id}/logs", "/api/images", "/api/images/pull"}
    assert templates == exercised


@pytest.mark.parametrize("headers", BAD_AUTH)
@pytest.mark.parametrize("method,path,body", ROUTES)
def test_every_route_rejects_bad_tokens(client, method, path, body, headers):
    res = client.request(method, path, json=body, headers=headers)
    assert res.status_code == 401
    assert res.headers["www-authenticate"] == "Bearer"


def test_rejected_calls_change_nothing(client):
    web = task_by_name(client, "web")
    client.post(f"/api/tasks/{web['id']}/stop", headers={"Authorization": "Bearer wrong"})
    client.delete(f"/api/tasks/{web['id']}", headers={})
    assert task_by_name(client, "web")["status"] == "running"


# -- validated input ----------------------------------------------------------

@pytest.mark.parametrize("name", [
    "", "-lead", ".lead", "_lead", "has space", "semi;colon", "$(id)", "a/b", "a" * 64, "ünï", "ok\n", "ok\nrm",
])
def test_bad_container_names_are_rejected(client, name):
    assert create(client, name=name).status_code == 422


@pytest.mark.parametrize("name", ["a", "0day", "web-1", "my_app.v2", "A" * 63])
def test_good_container_names_pass_validation(name):
    assert CreateTask(**{**GOOD, "name": name}).name == name


@pytest.mark.parametrize("image", [
    "", "UPPER/case", "nginx latest", "nginx;ls", "$(id)", "-nginx", "/nginx", "nginx\n",
    "a" * 256, "repo@sha256:" + "g" * 64, "repo@sha256:abc", "repo@md5:" + "a" * 64,
])
def test_bad_image_refs_are_rejected(client, image):
    assert create(client, image=image).status_code == 422
    assert client.post("/api/images/pull", json={"ref": image}, headers=AUTH).status_code == 422


@pytest.mark.parametrize("image", [
    "nginx", "nginx:1.27-alpine", "ghcr.io/org/app:v1.2.3", "localhost:5000/team/app:dev",
    "repo@sha256:" + "a" * 64, "library/busybox@sha256:" + "0" * 64,
])
def test_good_image_refs_pass_validation(image):
    assert CreateTask(**{**GOOD, "image": image}).image == image


@pytest.mark.parametrize("key", ["", "1BAD", "has-dash", "has space", "A=B", "KEY\n", "é", "X" * 129])
def test_bad_env_names_are_rejected(client, key):
    assert create(client, env={key: "v"}).status_code == 422


@pytest.mark.parametrize("key", ["A", "_x", "DATABASE_URL", "x1_2", "X" * 128])
def test_good_env_names_pass_validation(key):
    assert CreateTask(**{**GOOD, "env": {key: "v"}}).env == {key: "v"}


@pytest.mark.parametrize("port", [
    {"container_port": 0, "host_port": 8080},
    {"container_port": 65536, "host_port": 8080},
    {"container_port": 80, "host_port": 80},      # privileged host port
    {"container_port": 80, "host_port": 1023},
    {"container_port": 80, "host_port": 65536},
    {"container_port": -1, "host_port": 8080},
    {"container_port": "http", "host_port": 8080},
])
def test_bad_port_mappings_are_rejected(client, port):
    assert create(client, ports=[port]).status_code == 422


def test_too_many_ports_are_rejected(client):
    ports = [{"container_port": 80, "host_port": 20000 + i} for i in range(21)]
    assert create(client, ports=ports).status_code == 422


@pytest.mark.parametrize("port", [
    {"container_port": 1, "host_port": 1024},
    {"container_port": 80, "host_port": 8080},
    {"container_port": 65535, "host_port": 65535},
])
def test_good_port_mappings_pass_validation(port):
    assert CreateTask(**{**GOOD, "ports": [port]}).ports[0].host_port == port["host_port"]


@pytest.mark.parametrize("patch", [
    {"cpus": 0.09}, {"cpus": 16.1}, {"memory_mb": 31}, {"memory_mb": 65537}, {"command": "x" * 1001},
])
def test_resource_limits_are_enforced(client, patch):
    assert create(client, **patch).status_code == 422


def test_rejected_input_never_reaches_the_runtime(client):
    before = len(client.get("/api/tasks", headers=AUTH).json())
    create(client, name="-bad")
    assert len(client.get("/api/tasks", headers=AUTH).json()) == before


# -- protected containers -----------------------------------------------------

@pytest.mark.parametrize("action", ["stop", "kill", "restart"])
def test_protected_container_actions_are_refused_and_nothing_changes(client, action):
    me = task_by_name(client, "rdc-backend")
    res = client.post(f"/api/tasks/{me['id']}/{action}", headers=AUTH)
    assert res.status_code == 409
    assert task_by_name(client, "rdc-backend")["status"] == me["status"]


def test_protected_container_cannot_be_removed(client):
    me = task_by_name(client, "rdc-backend")
    assert client.delete(f"/api/tasks/{me['id']}", headers=AUTH).status_code == 409
    assert task_by_name(client, "rdc-backend")["id"] == me["id"]


def test_every_demo_protected_container_is_guarded(client):
    protected = [t for t in client.get("/api/tasks", headers=AUTH).json() if t["protected"]]
    assert protected
    for t in protected:
        for action in ("stop", "kill", "restart"):
            assert client.post(f"/api/tasks/{t['id']}/{action}", headers=AUTH).status_code == 409
        assert client.delete(f"/api/tasks/{t['id']}", headers=AUTH).status_code == 409


# The same guard on the real Docker runtime, driven by a fake client.

def fake_container(name, labels, cid="c0ffee" + "0" * 58, status="running"):
    c = MagicMock()
    c.id, c.short_id, c.name, c.status, c.labels = cid, cid[:12], name, status, labels
    c.attrs = {"State": {"Running": True}, "Config": {"Image": "img:1", "Env": ["SECRET=hunter2", "PLAIN=1"]},
               "NetworkSettings": {"Networks": {}, "Ports": {}}, "Created": ""}
    return c


def docker_runtime(container, own_id=""):
    client = MagicMock()
    client.containers.get.return_value = container
    client.containers.list.return_value = [container]
    rt = DockerRuntime(client=client)
    rt.own_id = own_id
    return rt


@pytest.mark.parametrize("action", ["stop", "kill", "restart"])
def test_docker_runtime_refuses_labelled_containers(action):
    c = fake_container("rdc-frontend", {PROTECTED_LABEL: "true"})
    rt = docker_runtime(c)
    with pytest.raises(Conflict):
        rt.act("c0ffee", action)
    getattr(c, action).assert_not_called()


def test_docker_runtime_refuses_to_remove_labelled_containers():
    c = fake_container("rdc-frontend", {PROTECTED_LABEL: "true"})
    with pytest.raises(Conflict):
        docker_runtime(c).remove("c0ffee")
    c.remove.assert_not_called()


def test_docker_runtime_refuses_a_shell_in_the_stack():
    """That shell would hand over API_TOKEN and the Docker socket."""
    rt = docker_runtime(fake_container("rdc-backend", {PROTECTED_LABEL: "true"}))
    with pytest.raises(Conflict):
        rt.open_shell("c0ffee")
    rt.api.exec_create.assert_not_called()


@pytest.mark.parametrize("ref", ["", "..", "../images", "a/b", "a?b", "a b", "a\n", "-x", "a" * 256])
def test_docker_runtime_rejects_bad_container_refs(ref):
    rt = docker_runtime(fake_container("x", {}))
    with pytest.raises(NotFound):
        rt.get_task(ref)
    rt.client.containers.get.assert_not_called()


@pytest.mark.parametrize("ref", ["web", "c0ffee", "c0ffee" + "0" * 58, "my_app-web.1"])
def test_docker_runtime_accepts_names_and_ids(ref):
    docker_runtime(fake_container("x", {})).get_task(ref)


def test_docker_runtime_protects_its_own_container_without_a_label():
    c = fake_container("backend", {}, cid="abc123" + "0" * 58)
    rt = docker_runtime(c, own_id="abc123")
    assert rt.get_task("abc123").protected
    with pytest.raises(Conflict):
        rt.remove("abc123")
    c.remove.assert_not_called()


def test_docker_runtime_still_manages_unprotected_containers():
    c = fake_container("scratch", {"rdc.managed": "true"})
    rt = docker_runtime(c)
    assert not rt.get_task("c0ffee").protected
    rt.act("c0ffee", "stop")
    c.stop.assert_called_once()
    rt.remove("c0ffee")
    c.remove.assert_called_once()


def test_a_label_other_than_true_does_not_protect():
    assert not docker_runtime(fake_container("x", {PROTECTED_LABEL: "false"})).get_task("c0ffee").protected


# -- env values stay on the server -------------------------------------------

def test_env_responses_carry_names_only(client):
    for t in client.get("/api/tasks", headers=AUTH).json():
        assert all("=" not in k for k in t["env"])
    db = task_by_name(client, "db")
    assert "secret" not in client.get(f"/api/tasks/{db['id']}", headers=AUTH).text.lower().replace("postgres_password", "")


def test_created_container_env_values_are_not_echoed(client):
    client.post("/api/images/pull", json={"ref": "busybox:1.36"}, headers=AUTH)
    res = create(client, name="envtest", image="busybox:1.36", env={"API_KEY": "s3cr3t-value"})
    assert res.status_code == 201
    assert res.json()["env"] == ["API_KEY"]
    assert "s3cr3t-value" not in res.text
    assert "s3cr3t-value" not in client.get("/api/tasks", headers=AUTH).text


def test_docker_runtime_env_names_only():
    c = fake_container("app", {})
    task = docker_runtime(c).get_task("c0ffee")
    assert task.env == ["SECRET", "PLAIN"]
    assert "hunter2" not in task.model_dump_json()


# -- ports bind to localhost --------------------------------------------------

def test_published_ports_bind_to_localhost_by_default():
    client = MagicMock()
    client.images.get.return_value = SimpleNamespace()
    run = client.containers.create
    run.return_value = fake_container("web2", {"rdc.managed": "true"})
    rt = DockerRuntime(client=client)
    rt.create_task(CreateTask(**GOOD, ports=[{"container_port": 80, "host_port": 18080}]))
    assert run.call_args.kwargs["ports"] == {"80/tcp": ("127.0.0.1", 18080)}
    assert run.call_args.kwargs["labels"] == {"rdc.managed": "true"}


def test_a_container_that_fails_to_start_is_removed():
    client = MagicMock()
    c = client.containers.create.return_value
    c.start.side_effect = APIError("port is already allocated")
    with pytest.raises(BadRequest, match="already allocated"):
        DockerRuntime(client=client).create_task(CreateTask(**GOOD))
    c.remove.assert_called_once_with(force=True)


# -- rejected input is not repeated back --------------------------------------

def test_validation_errors_do_not_echo_env_values(client):
    res = create(client, env={"BAD-KEY": "s3cr3t-value"})
    assert res.status_code == 422
    assert "BAD-KEY" in res.json()["detail"]
    assert "s3cr3t-value" not in res.text


def test_a_rejected_token_is_not_printed_at_startup():
    with pytest.raises(ValueError) as exc:
        Settings(API_TOKEN="sh0rt")
    assert "sh0rt" not in str(exc.value)


@pytest.mark.parametrize("path", ["/openapi.json", "/docs", "/redoc"])
def test_no_schema_or_docs_without_a_token(client, path):
    assert client.get(path).status_code == 404


# -- terminal handshake -------------------------------------------------------

def open_terminal(client, name, first, **headers):
    """Send one frame and return the close code, or None if a shell opened."""
    with client.websocket_connect(f"/ws/terminal/{task_by_name(client, name)['id']}", headers=headers) as ws:
        ws.send_text(first)
        try:
            while True:
                if "demo$ " in ws.receive_text():
                    return None
        except WebSocketDisconnect as exc:
            return exc.code


GOOD_AUTH = json.dumps({"type": "auth", "token": TOKEN})


def test_no_terminal_in_the_stack(client):
    assert open_terminal(client, "rdc-backend", GOOD_AUTH) == 4409


@pytest.mark.parametrize("origin", ["https://evil.example", "http://testserver.evil.example", "http://testserver:81", "null", ""])
def test_terminal_refuses_other_origins(client, origin):
    assert open_terminal(client, "web", GOOD_AUTH, origin=origin) == 4403


@pytest.mark.parametrize("origin", ["http://testserver", "http://localhost:3000"])
def test_terminal_accepts_same_and_configured_origins(client, origin):
    assert open_terminal(client, "web", GOOD_AUTH, origin=origin) is None


@pytest.mark.parametrize("first", ["[]", '"x"', "null", "not json", '{"type":"auth"}', '{"type":"auth","token":5}',
                                   '{"type":"auth","token":"\\ud800"}'])
def test_malformed_first_frames_are_refused_cleanly(client, first):
    assert open_terminal(client, "web", first) == 4401
