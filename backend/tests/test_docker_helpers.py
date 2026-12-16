import socket
import threading
from unittest.mock import MagicMock

import pytest

from app.metrics import in_container
from app.runtime.docker_runtime import DockerRuntime, DockerShell, cpu_percent, format_ports, memory_usage


def test_cpu_percent_matches_docker_stats_formula():
    stats = {
        "cpu_stats": {"cpu_usage": {"total_usage": 2_000_000}, "system_cpu_usage": 20_000_000, "online_cpus": 4},
        "precpu_stats": {"cpu_usage": {"total_usage": 1_000_000}, "system_cpu_usage": 10_000_000},
    }
    assert cpu_percent(stats) == 40.0  # 1e6 / 1e7 * 4 cores * 100
    assert cpu_percent({}) == 0.0
    assert cpu_percent({**stats, "precpu_stats": stats["cpu_stats"]}) == 0.0


def test_memory_excludes_page_cache():
    stats = {"memory_stats": {"usage": 100, "limit": 1000, "stats": {"inactive_file": 30}}}
    assert memory_usage(stats) == (70, 1000)
    assert memory_usage({"memory_stats": {"usage": 50, "limit": 9, "stats": {"total_inactive_file": 60}}}) == (0, 9)


def test_format_ports():
    ports = {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8080"}, {"HostIp": "::", "HostPort": "8080"}],
             "443/tcp": None, "53/udp": [{"HostIp": "0.0.0.0", "HostPort": "5353"}]}
    assert format_ports(ports) == "443/tcp, 5353->53/udp, 127.0.0.1:8080->80/tcp, 8080->80/tcp"
    assert format_ports(None) == ""


def test_idle_shell_outlives_the_sdk_request_timeout():
    ours, daemon = socket.socketpair()
    ours.settimeout(0.05)  # the Docker SDK leaves its request timeout (60 s) here
    shell = DockerShell(MagicMock(), "exec", ours)
    threading.Timer(0.3, daemon.sendall, [b"still here"]).start()
    assert shell.read() == b"still here"


def test_close_unblocks_a_waiting_read():
    ours, daemon = socket.socketpair()
    shell = DockerShell(MagicMock(), "exec", ours)
    threading.Timer(0.1, shell.close).start()
    assert shell.read() == b""


def test_close_ends_the_shell_left_in_the_container():
    ours, daemon = socket.socketpair()
    DockerShell(MagicMock(), "exec", ours).close()
    sent = b""
    while chunk := daemon.recv(16):
        sent += chunk
    assert sent == b"\x03\x04\x04"


CID = "3f2a9c1b7d10" + "ab" * 26


@pytest.mark.parametrize("cgroup,expected", [
    (f"12:cpu:/docker/{CID}\n", True),                       # v1
    (f"0::/../{CID}\n", True),                               # v2, cgroupfs, seen from a sibling
    (f"0::/../docker-{CID}.scope\n", True),                  # v2, systemd
    (f"0::/../../kubepods.slice/cri-containerd-{CID}.scope\n", True),
    ("0::/\n", True),                                        # the backend itself
    ("0::/../../system.slice/docker.service\n", False),      # dockerd is a host process
    ("0::/../../init.scope\n", False),
    ("0::/../..\n", False),
])
def test_process_kind_from_cgroup(cgroup, expected):
    assert in_container(cgroup, self_in_container=True) is expected


def test_root_cgroup_is_the_host_when_not_in_a_container():
    assert not in_container("0::/\n", self_in_container=False)


def test_host_name_comes_from_the_engine():
    client = MagicMock()
    client.info.return_value = {"Name": "build-box"}
    client.containers.list.return_value = []
    rt = DockerRuntime(client=client)
    rt.start()
    rt.close()
    assert rt.host == "build-box"
