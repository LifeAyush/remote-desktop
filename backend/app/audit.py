"""Audit trail for destructive and privileged actions.

One JSON line per action: timestamp, action, container, outcome and client IP.
Only those fields are ever written. Tokens, headers and env values are never
passed in, so they cannot leak into the log.
"""

import json
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Deque, Dict, List, Optional

OUTCOMES = ("ok", "denied", "error")


class AuditLog:
    def __init__(self, path: str = "", keep: int = 1000):
        self._path = path
        self._lock = threading.Lock()
        self._recent: Deque[Dict[str, str]] = deque(maxlen=keep)

    def record(self, action: str, container: str, outcome: str, client_ip: Optional[str]) -> Dict[str, str]:
        assert outcome in OUTCOMES, outcome
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "action": action,
            "container": container,
            "outcome": outcome,
            "client_ip": client_ip or "unknown",
        }
        line = json.dumps(entry)
        with self._lock:
            self._recent.append(entry)
            if self._path:
                with open(self._path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            else:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
        return entry

    def latest(self, limit: int) -> List[Dict[str, str]]:
        """Newest first."""
        with self._lock:
            return list(self._recent)[::-1][:limit]
