"""Autonomous teams: named teammates that take their work from a shared task queue.

The lead (the main agent) hires teammates, then hands the team a list of tasks with `run`.
Each teammate pulls the next task itself: a free teammate never waits for the lead to
assign it something, and when the queue is empty everyone stops.

Unlike a one-shot sub agent, a teammate keeps its message history across tasks, so later
work can build on earlier work. Hub and spoke: teammates never talk to each other; each one
reports only to the lead, through the run's mailbox.

    Lead --team(action="run", tasks=[...])--> shared task queue
    each teammate's work loop: take the next task (under a lock) -> agent loop -> report -> repeat
    queue empty -> the loop ends; the lead gets every report
"""

import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator

MAX_TEAMMATES = 4
RUN_SECONDS = 600  # the longest a run blocks the lead
REPORT_CHARS = 200  # how much of a report the chat shows

# Does one task: (teammate's messages, steps for Inspect, its name) -> (answer, finished).
Work = Callable[[list[dict], list[dict], str], tuple[str, bool]]


class Teammate:
    """One teammate: its name, role and history (kept across tasks)."""

    def __init__(self, name: str, role: str, messages: list[dict]):
        self.name, self.role = name, role
        self.messages = messages
        self.working = False
        self.done = 0  # tasks finished


class Team:
    """A chat's team: the roster, and the shared queue of tasks they pull from."""

    def __init__(self) -> None:
        self.roster: dict[str, Teammate] = {}
        self.queue: deque[str] = deque()
        self.lock = threading.Lock()  # so two teammates never take the same task

    def hire(self, name: str, role: str, messages: list[dict]) -> str:
        if not name or not role:
            return "Error: give the teammate a name and a role."
        if name in self.roster:
            return f"Error: {name} is already on the team."
        if len(self.roster) >= MAX_TEAMMATES:
            return f"Error: the team is full ({MAX_TEAMMATES} teammates)."
        self.roster[name] = Teammate(name, role, messages)
        return f"Hired {name} ({role})."

    def cannot_run(self, tasks: list[str]) -> str | None:
        """Why `run` can't start these tasks, or None if it can."""
        if not self.roster:
            return "Error: the team is empty. Hire teammates first."
        if not tasks:
            return "Error: give the team at least one task."
        if self.queue or any(t.working for t in self.roster.values()):
            return "Error: the team is still busy with an earlier run."
        return None

    def run(self, tasks: list[str], steps: list[dict], work: Work) -> Iterator[dict]:
        """Queue the tasks, start every teammate pulling from the queue, and yield each
        report as it comes in. Ends when every task is reported, or after RUN_SECONDS."""
        mailbox: queue.Queue = queue.Queue()  # this run's reports
        self.queue.extend(tasks)
        for teammate in self.roster.values():
            args = (teammate, steps, work, mailbox)
            threading.Thread(target=self.work_loop, args=args, daemon=True).start()

        deadline = time.monotonic() + RUN_SECONDS
        for _ in tasks:  # one report per task
            try:
                yield mailbox.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                with self.lock:
                    self.queue.clear()  # too slow: nobody starts anything new
                return

    def work_loop(self, teammate: Teammate, steps: list[dict], work: Work, mailbox: queue.Queue) -> None:
        """One teammate's thread: take the next task, do it, report, repeat until the queue is empty."""
        while True:
            with self.lock:
                if not self.queue:
                    return
                task = self.queue.popleft()
                teammate.working = True
            teammate.messages.append({"role": "user", "content": task})
            try:
                answer, finished = work(teammate.messages, steps, teammate.name)
            except Exception:  # a crash fails just this task
                answer, finished = "", False
            # The loop doesn't add its final answer to the history; the next task needs it.
            teammate.messages.append({"role": "assistant", "content": answer})
            teammate.done += 1
            teammate.working = False
            mailbox.put({"name": teammate.name, "task": task, "ok": finished, "text": answer or "Not finished."})

    def status(self) -> str:
        if not self.roster:
            return "The team is empty. Hire a teammate first."
        lines = [
            f"{t.name} ({t.role}): {'working' if t.working else 'idle'}, {t.done} tasks done"
            for t in self.roster.values()
        ]
        return "\n".join(lines + [f"{len(self.queue)} tasks waiting in the queue."])


# Per session id, so each chat has its own team. In memory only.
teams: dict[str, Team] = {}


def report_line(report: dict) -> str:
    """A report as the chat shows it: [name] ✓ the start of the answer."""
    text = " ".join(report["text"].split())
    if len(text) > REPORT_CHARS:
        text = text[:REPORT_CHARS].rstrip() + "…"
    return f"[{report['name']}] {'✓' if report['ok'] else '✕'} {text}"
