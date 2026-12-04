"""Each /chat reply gets a stop flag; its loops check it on every piece and before every tool."""

import threading

# A flag that's never set: for calls with nothing to stop them, like compaction.
NEVER = threading.Event()
flags: dict[str, threading.Event] = {}


def new_flag(session_id: str) -> threading.Event:
    flags[session_id] = threading.Event()
    return flags[session_id]


def request_stop(session_id: str) -> bool:
    """Stop the chat's reply; False if it has none."""
    flag = flags.get(session_id)
    if flag is None:
        return False
    flag.set()
    return True
