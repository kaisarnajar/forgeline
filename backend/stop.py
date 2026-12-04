"""Stopping a reply: each /chat request gets a stop flag; /stop sets it.

The agent loops of that reply (its plan steps, sub agents and teammates too) check the flag
on every streamed piece and before every tool, and end early once it's set.
"""

import threading

# A flag that's never set: for calls with nothing to stop them, like compaction.
NEVER = threading.Event()
# Per session id, the flag of the chat's latest reply.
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
