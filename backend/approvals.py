"""Approval mode: tools that change things wait here until the user allows or denies them."""

import threading
from collections.abc import Callable
from itertools import count

NEEDS_APPROVAL = {"write_file", "edit_file", "delete_file", "move_file", "run_python", "worktree"}

# (who asks, tool name, its arguments) -> allowed
Ask = Callable[[str, str, str], bool]

# Per session; the browser polls /approvals for these, from any agent, sub agent or teammate.
pending: dict[str, list[dict]] = {}
approval_ids = count(1)


def ask(session_id: str, stop: threading.Event, who: str, name: str, arguments: str) -> bool:
    """Wait for the user's answer; False if they deny it or the reply is stopped."""
    request = {
        "id": next(approval_ids),
        "who": who,
        "name": name,
        "arguments": arguments,
        "answered": threading.Event(),
        "allowed": False,
    }
    waiting = pending.setdefault(session_id, [])
    waiting.append(request)
    try:
        while not request["answered"].wait(0.5):
            if stop.is_set():
                return False
        return request["allowed"]
    finally:
        waiting.remove(request)


def answer(session_id: str, approval_id: int, allowed: bool) -> bool:
    for request in pending.get(session_id, []):
        if request["id"] == approval_id:
            request["allowed"] = allowed
            request["answered"].set()
            return True
    return False


def listing(session_id: str) -> list[dict]:
    return [{key: r[key] for key in ("id", "who", "name", "arguments")} for r in pending.get(session_id, [])]


def deny_all(session_id: str) -> None:
    """For a deleted chat: nobody can answer, so its waiting agents are denied."""
    for request in list(pending.pop(session_id, [])):
        request["answered"].set()
