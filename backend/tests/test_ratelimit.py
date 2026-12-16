import json

import pytest
from starlette.websockets import WebSocketDisconnect

from app.ratelimit import FailureLimiter
from tests.conftest import AUTH, TOKEN, task_by_name

BAD = {"Authorization": "Bearer nope"}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture()
def clock(client):
    c = Clock()
    client.app.state.auth_limiter = FailureLimiter(3, 60.0, clock=c)
    return c


def fail(client, n):
    return [client.get("/api/tasks", headers=BAD).status_code for _ in range(n)]


def test_unit_window_and_threshold():
    c = Clock()
    lim = FailureLimiter(2, 10.0, clock=c)
    assert lim.retry_after("a") == 0
    assert lim.record_failure("a") is False
    assert lim.record_failure("a") is True
    assert lim.retry_after("a") == 10
    assert lim.retry_after("b") == 0
    c.now += 4
    assert lim.retry_after("a") == 6
    c.now += 6
    assert lim.retry_after("a") == 0


def test_limit_disabled_with_zero():
    lim = FailureLimiter(0, 10.0)
    for _ in range(100):
        lim.record_failure("a")
    assert lim.retry_after("a") == 0


def test_429_after_n_failures(client, clock):
    assert fail(client, 3) == [401, 401, 401]
    r = client.get("/api/tasks", headers=BAD)
    assert r.status_code == 429
    assert r.headers["Retry-After"] == "60"


def test_blocked_client_is_refused_even_with_the_right_token(client, clock):
    fail(client, 3)
    assert client.get("/api/tasks", headers=AUTH).status_code == 429


def test_recovers_after_the_window(client, clock):
    fail(client, 3)
    clock.now += 59
    assert client.get("/api/tasks", headers=AUTH).status_code == 429
    clock.now += 1
    assert client.get("/api/tasks", headers=AUTH).status_code == 200


def test_successes_are_not_counted(client, clock):
    for _ in range(20):
        assert client.get("/api/tasks", headers=AUTH).status_code == 200
    assert fail(client, 2) == [401, 401]
    assert client.get("/api/tasks", headers=AUTH).status_code == 200


def test_requests_without_a_token_cannot_lock_the_operator_out(client, clock):
    """Any web page can make the operator's browser send these."""
    for headers in ({}, {"Authorization": "Basic dXNlcjpwYXNz"}, {"Authorization": "Bearer "}):
        assert [client.get("/api/tasks", headers=headers).status_code for _ in range(4)] == [401] * 4
    assert client.get("/api/tasks", headers=AUTH).status_code == 200


def test_failures_and_the_block_are_audited(client, clock):
    fail(client, 4)  # the fourth is already refused with 429 and not logged
    client.app.state.auth_limiter = FailureLimiter(100, 60.0)
    got = [(e["action"], e["container"], e["outcome"]) for e in reversed(client.get("/api/audit", headers=AUTH).json()["entries"])]
    assert got == [("auth.fail", "api", "denied")] * 3 + [("auth.blocked", "api", "denied")]


def ws_auth(client, task_id, token):
    with client.websocket_connect(f"/ws/terminal/{task_id}") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": token}))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        return exc.value.code


def test_websocket_failures_are_limited(client, clock):
    web = task_by_name(client, "web")
    assert [ws_auth(client, web["id"], "wrong") for _ in range(3)] == [4401] * 3
    assert ws_auth(client, web["id"], TOKEN) == 4429


def test_sockets_opened_before_the_limit_get_no_extra_guesses(client, clock):
    sockets = [client.websocket_connect("/ws/terminal/web") for _ in range(8)]
    opened = [s.__enter__() for s in sockets]
    codes = []
    try:
        for ws in opened:
            ws.send_text(json.dumps({"type": "auth", "token": "wrong"}))
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_text()
            codes.append(exc.value.code)
    finally:
        for s in sockets:
            s.__exit__(None, None, None)
    assert codes == [4401] * 3 + [4429] * 5


def test_websocket_and_http_share_one_budget(client, clock):
    web = task_by_name(client, "web")
    fail(client, 2)
    assert ws_auth(client, web["id"], "wrong") == 4401
    assert client.get("/api/tasks", headers=AUTH).status_code == 429


def test_websocket_success_is_not_counted(client, clock):
    web = task_by_name(client, "web")
    for _ in range(5):
        with client.websocket_connect(f"/ws/terminal/{web['id']}") as ws:
            ws.send_text(json.dumps({"type": "auth", "token": TOKEN}))
            ws.send_text(json.dumps({"type": "input", "data": "exit\r"}))
    assert client.get("/api/tasks", headers=AUTH).status_code == 200
