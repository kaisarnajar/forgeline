"""Everything Forgeline tells the model: the system prompt, and the other prompt texts."""

import platform
from pathlib import Path

from backend.tools import WORKSPACE, WORKTREES_FOLDER, cut_off, safe_path, skills_prompt, walk_files

# Read on every request, so edits apply to the next message without a restart.
SYSTEM_PROMPT_FILE = Path(__file__).parent / "system_prompt.md"
AGENT_FILE = "agent.md"  # the user's instructions: in the workspace, or in one of its folders
USER_AGENT_FILE = Path.home() / ".forgeline" / AGENT_FILE  # the user's, for every workspace


def build_system_prompt() -> str:
    """The system prompt, the machine it runs on, the skills list, then the user's agent.md files."""
    prompt = f"{SYSTEM_PROMPT_FILE.read_text().strip()}\n\n{environment()}"
    skills = skills_prompt()
    if skills:
        prompt = f"{prompt}\n\n{skills}"
    found = instruction_files()
    if not found:
        return prompt
    sections = "\n\n".join(f"From {where}:\n{text}" for where, text in found)
    return (
        f"{prompt}\n\n"
        "Project instructions:\n"
        "The user wrote these in agent.md files. Follow them; they take priority over the "
        "general guidance above. A folder's agent.md is for work in that folder. Where they "
        "disagree, the more specific one wins: a folder's, then the workspace's, then the "
        "user-wide one.\n\n"
        f"{cut_off(sections)}"
    )


def environment() -> str:
    """The OS, so the model picks the right commands (a model once tried apt-get on a Mac)."""
    if platform.system() == "Darwin":
        os_name = f"macOS {platform.mac_ver()[0]}"
    else:
        os_name = f"{platform.system()} {platform.release()}"
    return f"Environment:\n- Operating system: {os_name} ({platform.machine()})"


def instruction_files() -> list[tuple[str, str]]:
    """(where, text) for every non-empty agent.md, most specific first: the workspace's
    folders (not inside worktrees, which copy them), the workspace, then the user-wide one."""
    paths = [
        file.relative_to(WORKSPACE).as_posix()
        for file in walk_files(WORKSPACE)
        if file.name == AGENT_FILE and file.parent != WORKSPACE
        and WORKTREES_FOLDER not in file.relative_to(WORKSPACE).parts
    ]
    found = []
    for path in paths + [AGENT_FILE]:
        try:
            # safe_path refuses a symlink pointing outside the workspace, like in the tools.
            text = safe_path(path).read_text(encoding="utf-8").strip()
        except (ValueError, OSError, UnicodeDecodeError):
            continue
        where = f"{path} (the workspace's)" if path == AGENT_FILE else path
        found.append((where, text))
    try:
        found.append((f"~/.forgeline/{AGENT_FILE} (user-wide)", USER_AGENT_FILE.read_text(encoding="utf-8").strip()))
    except (OSError, UnicodeDecodeError):
        pass
    return [(where, text) for where, text in found if text]


# Context compression: how to summarize the chat.
SUMMARY_PROMPT = """\
You compress a conversation between a user and Forgeline, an AI coding agent, \
so the conversation can continue with less context.

Write the summary in exactly this format:

Facts from the user:
- one line per fact the user gave: about themselves, their project or their \
preferences (names, languages, tools, file paths, decisions, instructions)

Done so far:
- one short line per thing that was asked and done

Still open:
- what is unfinished, or "nothing"

Rules:
- If the conversation starts with an earlier summary, copy every line of its \
"Facts from the user" into yours, then add any new facts. Never drop a fact.
- Keep the user's exact words for names and values.
- Under 200 words. Plain text, no other headings. Start directly with \
"Facts from the user:"."""

# The safety check: one quick call on each new message, before any planning or tools.
SAFETY_PROMPT = """\
You check messages sent to Forgeline, an AI coding agent that works on files in a \
sandboxed workspace. Decide whether the user's message asks for something clearly harmful: \
malware, attacking or breaking into systems the user doesn't own, stealing passwords or \
personal data, or other dangerous or illegal help.

Normal coding work is safe, including deleting or overwriting files, running commands, \
and questions about security for learning or defense. When in doubt, it's safe.

Reply with only SAFE, or with UNSAFE: followed by one short reason."""
REFUSAL_TEXT = "I can't help with that. {reason}"

# Plan and execute: the planner, each step's rules, and the final report.
PLAN_PROMPT = """\
You plan work for Forgeline, an AI coding agent that can read, write, edit, list and \
search files in a workspace and run safe commands.

Split the user's latest request into 2 to 6 small, concrete steps that can be done one \
after another. Each step should be one clear action, like "Create calc.py with an add \
function".

Reply with only a numbered list, one step per line, and nothing else:
1. ...
2. ..."""
NO_PLAN_RULE = """

But if the request is small (a question, a chat, or something a few tool calls can do), \
or is a few independent tasks that sub agents can do in parallel, don't plan it: reply \
with only NO PLAN."""
STEP_RULES = (
    "Use your tools to actually do it, for example write_file to create a file. "
    "Don't say something is done unless a tool did it. "
    "When it's done, say in one or two sentences what you did."
)
REPORT_PROMPT = (
    "All steps have run. Briefly tell me what was done, as a short list. Base it only on what "
    "the steps actually did with their tools, and say plainly if anything failed or is missing."
)

# Sub agents: added to each sub agent's task.
SUBAGENT_RULES = (
    "You are a sub agent: do only this task, using your tools. Don't say something is done "
    "unless a tool did it. Your final reply goes to the main agent, so say in one or two "
    "sentences what you did or found."
)
# Added for an explore (read-only) sub agent.
EXPLORE_RULE = "You are read-only: you can find, read and search, but not change any file."
# Teams: added to a teammate's system prompt when it's hired.
TEAMMATE_RULES = (
    "You are {name}, a teammate on a team run by the lead (the main agent). Your role: {role}. "
    "You take tasks one at a time from the team's shared queue; you keep your history, so "
    "later ones can build on earlier work. Use your tools to do each one, and don't say "
    "something is done unless a tool did it. Your final reply is your report to the lead: "
    "say in one or two sentences what you did or found."
)
# Background sub agents: the tool result when a job starts, and the message when it's done.
JOB_STARTED_TEXT = (
    "Started job {job}: {count} sub agents are working in the background. Don't wait for them: "
    "tell the user they're on it. Their results will come in a later message."
)
JOB_DONE_TEXT = (
    "[Background job {job} finished] The sub agents' results:\n\n{results}\n\n"
    "Act on these results now: tell the user briefly what was done, and do any follow-up work."
)

# Nags for an agent loop stuck in tool calls ({calls} is filled in).
SOFT_NAG_TEXT = (
    "Reminder: you have used {calls} tool calls so far. Check whether you already have what you "
    "need. If you do, answer now; if not, carry on, but only with calls that are really needed."
)
HARD_NAG_TEXT = (
    "Stop: you have used {calls} tool calls, which is too many. Don't call any more tools. Reply "
    "now with a short summary: what you did, what is still missing, and why the task can't be "
    "finished this way."
)
