"""Teams: named teammates that the lead (the main agent) hires and assigns work to.

Unlike a one-shot sub agent, a teammate keeps its message history across assignments, so
follow-ups can build on earlier work. Hub and spoke: teammates never talk to each other;
each one reports only to the lead, through the team's mailbox.

    Lead --(hire / assign / wait / team_status)--> Team (roster + reports mailbox)
    Team --> each teammate on its own daemon thread --> reports --> Lead
"""

import queue
import threading
import time
from collections.abc import Callable, Iterator

MAX_TEAMMATES = 4
WAIT_SECONDS = 600  # the longest `wait` blocks the lead
REPORT_CHARS = 200  # how much of a report the chat shows

# Does one assignment: (teammate's messages, steps for Inspect, its name) -> (answer, finished).
Work = Callable[[list[dict], list[dict], str], tuple[str, bool]]


class Teammate:
    """One teammate: its history, and an inbox of assignments worked on a daemon thread."""

    def __init__(self, name: str, role: str, messages: list[dict], mailbox: queue.Queue, work: Work):
        self.name, self.role = name, role
        self.messages = messages  # kept across assignments
        self.mailbox = mailbox  # the team's: where reports go
        self.work = work
        self.inbox: queue.Queue = queue.Queue()  # (task, steps)
        self.done = 0  # assignments finished
        threading.Thread(target=self.run, daemon=True).start()

    @property
    def busy(self) -> bool:
        """Working on an assignment, or has one waiting."""
        return self.inbox.unfinished_tasks > 0

    def run(self) -> None:
        while True:
            task, steps = self.inbox.get()
            self.messages.append({"role": "user", "content": task})
            try:
                answer, finished = self.work(self.messages, steps, self.name)
            except Exception:  # a crash fails just this assignment
                answer, finished = "", False
            # The loop doesn't add its final answer to the history; the next assignment needs it.
            self.messages.append({"role": "assistant", "content": answer})
            self.done += 1
            self.mailbox.put({"name": self.name, "ok": finished, "text": answer or "Not finished."})
            self.inbox.task_done()


class Team:
    """A chat's team: the roster, and the mailbox where teammates leave their reports."""

    def __init__(self) -> None:
        self.roster: dict[str, Teammate] = {}
        self.mailbox: queue.Queue = queue.Queue()
        self.owed = 0  # reports still owed to the lead: one per assignment

    def hire(self, name: str, role: str, messages: list[dict], work: Work) -> str:
        if not name or not role:
            return "Error: give the teammate a name and a role."
        if name in self.roster:
            return f"Error: {name} is already on the team."
        if len(self.roster) >= MAX_TEAMMATES:
            return f"Error: the team is full ({MAX_TEAMMATES} teammates)."
        self.roster[name] = Teammate(name, role, messages, self.mailbox, work)
        return f"Hired {name} ({role})."

    def assign(self, name: str, task: str, steps: list[dict]) -> str:
        teammate = self.roster.get(name)
        if teammate is None:
            return f"Error: nobody called {name} is on the team. Hire them first."
        if not task:
            return "Error: give the teammate a task."
        teammate.inbox.put((task, steps))
        self.owed += 1
        return f"Assigned to {name}. Call wait to get their report."

    def wait(self) -> Iterator[dict]:
        """Every report still owed (or already in), as each arrives; gives up after WAIT_SECONDS."""
        deadline = time.monotonic() + WAIT_SECONDS
        while self.owed > 0 or not self.mailbox.empty():
            try:
                report = self.mailbox.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return
            self.owed -= 1
            yield report

    def status(self) -> str:
        if not self.roster:
            return "The team is empty. Hire a teammate first."
        return "\n".join(
            f"{t.name} ({t.role}): {'working' if t.busy else 'idle'}, {t.done} assignments done"
            for t in self.roster.values()
        )


# Per session id, so each chat has its own team. In memory only.
teams: dict[str, Team] = {}


def report_line(report: dict) -> str:
    """A report as the chat shows it: [name] ✓ the start of the answer."""
    text = " ".join(report["text"].split())
    if len(text) > REPORT_CHARS:
        text = text[:REPORT_CHARS].rstrip() + "…"
    return f"[{report['name']}] {'✓' if report['ok'] else '✕'} {text}"
