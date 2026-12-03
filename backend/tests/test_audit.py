"""The audit log: one entry per destructive action, with the right outcome."""
import json

import pytest

from app.audit import AuditLog
from tests.conftest import AUTH, TOKEN, task_by_name

GOOD = {"name": "audited", "image": "nginx:1.27-alpine", "env": {"DB_PASSWORD": "hunter2-secret"}}


def entries(client, limit=100):
    r = client.get(f"/api/audit?limit={limit}", headers=AUTH)
    assert r.status_code == 200
    return r.json()["entries"]  # newest first


def test_starts_empty(client):
    assert entries(client) == []


def test_create_is_audited(client):
    assert client.post("/api/tasks", json=GOOD, headers=AUTH).status_code == 201
    [e] = entries(client)
    assert (e["action"], e["container"], e["outcome"]) == ("create", "audited", "ok")
    assert e["client_ip"] and e["ts"]


@pytest.mark.parametrize("action", ["start", "stop", "restart", "kill"])
def test_each_action_writes_one_entry(client, action):
    db = task_by_name(client, "db")
    assert client.post(f"/api/tasks/{db['id']}/{action}", headers=AUTH).status_code == 200
    [e] = entries(client)
    assert (e["action"], e["container"], e["outcome"]) == (action, db["id"], "ok")


def test_remove_is_audited(client):
    created = client.post("/api/tasks", json=GOOD, headers=AUTH).json()
    assert client.delete(f"/api/tasks/{created['id']}", headers=AUTH).status_code == 204
    newest = entries(client)[0]
    assert (newest["action"], newest["container"], newest["outcome"]) == ("remove", created["id"], "ok")
    assert len(entries(client)) == 2


@pytest.mark.parametrize("action", ["stop", "kill", "restart"])
def test_protected_action_logged_as_denied(client, action):
    backend = task_by_name(client, "rdc-backend")
    assert client.post(f"/api/tasks/{backend['id']}/{action}", headers=AUTH).status_code == 409
    [e] = entries(client)
    assert (e["action"], e["container"], e["outcome"]) == (action, backend["id"], "denied")


def test_protected_remove_logged_as_denied(client):
    backend = task_by_name(client, "rdc-backend")
    assert client.delete(f"/api/tasks/{backend['id']}", headers=AUTH).status_code == 409
    [e] = entries(client)
    assert (e["action"], e["outcome"]) == ("remove", "denied")


def test_unknown_container_logged_as_error(client):
    assert client.post("/api/tasks/nope/stop", headers=AUTH).status_code == 404
    [e] = entries(client)
    assert (e["action"], e["container"], e["outcome"]) == ("stop", "nope", "error")


def test_reads_and_unknown_actions_are_not_audited(client):
    client.get("/api/tasks", headers=AUTH)
    assert client.post("/api/tasks/abc/explode", headers=AUTH).status_code == 404
    assert entries(client) == []


def test_terminal_open_and_close(client):
    web = task_by_name(client, "web")
    with client.websocket_connect(f"/ws/terminal/{web['id']}") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": TOKEN}))
        ws.receive_text()
        ws.send_text(json.dumps({"type": "input", "data": "exit\r"}))
        for _ in range(10):
            try:
                ws.receive_text()
            except Exception:
                break
    got = [(e["action"], e["outcome"]) for e in reversed(entries(client))]
    assert got == [("terminal.open", "ok"), ("terminal.close", "ok")]


def test_terminal_bad_token_logged_as_denied(client):
    web = task_by_name(client, "web")
    with client.websocket_connect(f"/ws/terminal/{web['id']}") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": "wrong"}))
        with pytest.raises(Exception):
            ws.receive_text()
    got = {(e["action"], e["outcome"]) for e in entries(client)}
    assert got == {("terminal.open", "denied"), ("auth.fail", "denied")}


def test_limit_and_newest_first(client):
    db = task_by_name(client, "db")
    for a in ("stop", "start", "restart"):
        client.post(f"/api/tasks/{db['id']}/{a}", headers=AUTH)
    assert [e["action"] for e in entries(client, limit=2)] == ["restart", "start"]
    assert client.get("/api/audit?limit=0", headers=AUTH).status_code == 422


def test_audit_endpoint_requires_token(client):
    assert client.get("/api/audit").status_code == 401
    assert client.get("/api/audit", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_no_token_or_env_value_in_any_entry(client):
    client.post("/api/tasks", json=GOOD, headers=AUTH)
    db = task_by_name(client, "db")
    client.post(f"/api/tasks/{db['id']}/stop", headers=AUTH)
    blob = json.dumps(entries(client))
    assert TOKEN not in blob
    assert "hunter2-secret" not in blob
    assert "DB_PASSWORD" not in blob


def test_file_sink_writes_json_lines(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(str(path))
    log.record("stop", "abc", "ok", "10.0.0.1")
    log.record("kill", "abc", "denied", None)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(l["action"], l["outcome"], l["client_ip"]) for l in lines] == [
        ("stop", "ok", "10.0.0.1"),
        ("kill", "denied", "unknown"),
    ]
    assert set(lines[0]) == {"ts", "action", "container", "outcome", "client_ip"}


def test_default_sink_is_stdout(capsys):
    AuditLog("").record("start", "abc", "ok", "127.0.0.1")
    assert json.loads(capsys.readouterr().out)["action"] == "start"


def test_keeps_only_recent_entries():
    log = AuditLog("", keep=3)
    for i in range(5):
        log.record("start", f"c{i}", "ok", None)
    assert [e["container"] for e in log.latest(10)] == ["c4", "c3", "c2"]
