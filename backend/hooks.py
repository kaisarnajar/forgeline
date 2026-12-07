"""Hooks: the user's own shell commands, run at four moments of the agent's work.

Each gets the event as JSON on stdin. Exit 0 is OK (its stdout is passed on where the event
allows it), exit 2 blocks (UserPromptSubmit and PreToolUse; stderr is the reason), and anything
else is a failed hook, which is shown but doesn't stop the work. hooks.json is read on every
event, so edits apply at once.
"""

import json
import os
import re
import subprocess
from pathlib import Path

from backend.tools import WORKSPACE, cut_off

# Outside the workspace, so the agent can't change or remove its own hooks.
CONFIG_FILE = Path(os.getenv("FORGELINE_HOOKS_CONFIG", Path(__file__).parent.parent / "hooks.json"))
EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop")
TOOL_EVENTS = ("PreToolUse", "PostToolUse")  # the ones a "matcher" applies to
TIMEOUT_SECONDS = 60
BLOCK = 2
NOTE_CHARS = 300  # how much of a hook's message the chat shows
ANSI_CODE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def load_config() -> dict[str, list[dict]]:
    """Each event's hooks; {} if there's no hooks.json. Raises ValueError if it's malformed."""
    if not CONFIG_FILE.exists():
        return {}
    try:
        data = json.loads(CONFIG_FILE.read_text())
    except json.JSONDecodeError as error:
        raise ValueError(f"{CONFIG_FILE.name} isn't valid: {error}")
    return check_config(data)


def check_text(text: str) -> str:
    """For the settings page: why this hooks.json text is invalid, or "" if it's fine (or empty)."""
    if not text.strip():
        return ""
    try:
        check_config(json.loads(text))
    except json.JSONDecodeError as error:
        return f"Not valid JSON: {error}"
    except ValueError as error:
        return str(error)
    return ""


def check_config(data) -> dict[str, list[dict]]:
    """The hooks in a parsed hooks.json; ValueError if it's malformed."""
    config = data.get("hooks", {}) if isinstance(data, dict) else None
    if not isinstance(config, dict):
        raise ValueError('it must be an object with "hooks" in it')
    for event, hooks in config.items():
        if event not in EVENTS:
            raise ValueError(f'unknown event "{event}"; use one of {", ".join(EVENTS)}')
        if not isinstance(hooks, list) or not all(isinstance(h, dict) and h.get("command") for h in hooks):
            raise ValueError(f'"{event}" must be a list of hooks, each with a "command"')
        for hook in hooks:
            try:
                re.compile(hook.get("matcher", ""))
            except re.error as error:
                raise ValueError(f'bad matcher "{hook["matcher"]}" in {event}: {error}')
    return config


def hooks_for(event: str, tool: str = "") -> list[dict]:
    """The event's hooks, and for tool events only those whose matcher matches the whole tool name."""
    try:
        hooks = load_config().get(event, [])
    except (OSError, ValueError):
        return []  # a broken hooks.json runs no hooks; /hooks shows why
    if event not in TOOL_EVENTS:
        return hooks
    return [h for h in hooks if not h.get("matcher") or re.fullmatch(h["matcher"], tool)]


def run(hook: dict, data: dict) -> tuple[int, str, str]:
    """Run one hook with the event on stdin; (exit code, stdout, stderr). -1 if it couldn't run."""
    # NO_COLOR asks tools not to color their output (Python's unittest does by default).
    env = {**os.environ, "NO_COLOR": "1", "FORGELINE_EVENT": data["event"], "FORGELINE_TOOL": data.get("tool", "")}
    path = data.get("arguments", {}).get("path") if isinstance(data.get("arguments"), dict) else None
    if path:
        env["FORGELINE_FILE"] = str(path)  # handy for formatters: black $FORGELINE_FILE
    try:
        # Through the shell, like a line typed in a terminal: these are the user's own commands.
        done = subprocess.run(
            hook["command"], shell=True, cwd=WORKSPACE, env=env, input=json.dumps(data),
            capture_output=True, text=True, timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return -1, "", f"took longer than {TIMEOUT_SECONDS} seconds and was stopped"
    except OSError as error:
        return -1, "", str(error)
    return done.returncode, plain(done.stdout), plain(done.stderr)


def plain(text: str) -> str:
    """Output without terminal color codes, which would show up as junk in the chat."""
    return ANSI_CODE.sub("", text).strip()


def note(event: str, status: str, text: str, tool: str = "", who: str = "") -> dict:
    """What the chat shows about a hook: "output", "blocked" or "failed"."""
    return {"event": event, "status": status, "text": text[:NOTE_CHARS], "tool": tool, "who": who}


def failed(event: str, code: int, stdout: str, stderr: str, tool: str, who: str) -> dict:
    reason = stderr or stdout
    if code != -1:  # -1: it didn't run at all, and the reason says why
        reason = f"exit code {code}: {reason}" if reason else f"exit code {code}"
    return note(event, "failed", reason, tool, who)


def base(event: str, session_id: str | None, who: str) -> dict:
    return {"event": event, "session_id": session_id, "workspace": str(WORKSPACE), "who": who or "main agent"}


def parse(arguments: str):
    """The tool's arguments as a dict when they're valid JSON, else the raw text."""
    try:
        return json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return arguments


def user_prompt_submit(prompt: str, session_id: str | None) -> tuple[str | None, str, list[dict]]:
    """Before a message goes to the model: (block reason or None, extra context, notes)."""
    data = {**base("UserPromptSubmit", session_id, ""), "prompt": prompt}
    context, notes = [], []
    for hook in hooks_for("UserPromptSubmit"):
        code, stdout, stderr = run(hook, data)
        if code == BLOCK:
            reason = stderr or stdout or "A hook blocked this message."
            return reason, "", notes + [note("UserPromptSubmit", "blocked", reason)]
        if code != 0:
            notes.append(failed("UserPromptSubmit", code, stdout, stderr, "", ""))
        elif stdout:
            context.append(stdout)
            notes.append(note("UserPromptSubmit", "output", stdout))
    return None, "\n\n".join(context), notes


def pre_tool_use(tool: str, arguments: str, session_id: str | None, who: str) -> tuple[str | None, list[dict]]:
    """Before a tool runs (and before its approval card): (block reason or None, notes)."""
    data = {**base("PreToolUse", session_id, who), "tool": tool, "arguments": parse(arguments)}
    notes = []
    for hook in hooks_for("PreToolUse", tool):
        code, stdout, stderr = run(hook, data)
        if code == BLOCK:
            reason = stderr or stdout or "A hook blocked this call."
            return f"Blocked by a hook: {reason}", notes + [note("PreToolUse", "blocked", reason, tool, who)]
        if code != 0:
            notes.append(failed("PreToolUse", code, stdout, stderr, tool, who))
    return None, notes


def post_tool_use(
    tool: str, arguments: str, result: str, session_id: str | None, who: str
) -> tuple[str, list[dict]]:
    """After a tool ran: (its result plus what the hooks printed, notes)."""
    data = {**base("PostToolUse", session_id, who), "tool": tool, "arguments": parse(arguments), "result": result}
    added, notes = [], []
    for hook in hooks_for("PostToolUse", tool):
        code, stdout, stderr = run(hook, data)
        if code != 0:
            notes.append(failed("PostToolUse", code, stdout, stderr, tool, who))
        elif stdout:
            added.append(stdout)
            notes.append(note("PostToolUse", "output", stdout, tool, who))
    if not added:
        return result, notes
    return cut_off(result + "".join(f"\n[Hook] {text}" for text in added)), notes


def stop(session_id: str | None) -> list[dict]:
    """When the reply is finished: notes for the chat (nothing goes back to the model)."""
    data = base("Stop", session_id, "")
    notes = []
    for hook in hooks_for("Stop"):
        code, stdout, stderr = run(hook, data)
        if code != 0:
            notes.append(failed("Stop", code, stdout, stderr, "", ""))
        elif stdout:
            notes.append(note("Stop", "output", stdout))
    return notes


def status_text() -> str:
    """For /hooks: each event's hooks, or why hooks.json couldn't be read."""
    try:
        config = load_config()
    except (OSError, ValueError) as error:
        return f"Hooks are off: {error}"
    if not any(config.values()):
        return f"No hooks. Add them to {CONFIG_FILE.name} (see hooks.example.json); edits apply at once."
    lines = []
    for event in EVENTS:
        for hook in config.get(event, []):
            matcher = f" [{hook['matcher']}]" if event in TOOL_EVENTS and hook.get("matcher") else ""
            lines.append(f"{event}{matcher}: {hook['command']}")
    return "\n".join(lines)
