"""Teammates keep their history and pull tasks from a shared queue; they report only to the lead."""

import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator

from psycopg.types.json import Jsonb

from backend import db

MAX_TEAMMATES = 4
RUN_SECONDS = 600  # the longest a run blocks the lead
REPORT_CHARS = 200  # how much of a report the chat shows

# (teammate's messages, steps for Inspect, its name, its agent type) -> (answer, finished)
Work = Callable[[list[dict], list[dict], str, str], tuple[str, bool]]


class Teammate:
    def __init__(self, name: str, role: str, messages: list[dict], agent_type: str):
        self.name, self.role, self.agent_type = name, role, agent_type
        self.messages = messages
        self.working = False
        self.done = 0


class Team:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.roster: dict[str, Teammate] = {}
        self.queue: deque[str] = deque()
        self.lock = threading.Lock()  # so two teammates never take the same task

    def hire(self, name: str, role: str, messages: list[dict], agent_type: str = "general") -> str:
        if not name or not role:
            return "Error: give the teammate a name and a role."
        if name in self.roster:
            return f"Error: {name} is already on the team."
        if len(self.roster) >= MAX_TEAMMATES:
            return f"Error: the team is full ({MAX_TEAMMATES} teammates)."
        self.roster[name] = Teammate(name, role, messages, agent_type)
        with db.connect() as connection:
            connection.execute(
                "INSERT INTO teammates (chat_id, name, role, agent_type, messages) VALUES (%s, %s, %s, %s, %s)",
                (self.session_id, name, role, agent_type, Jsonb(messages)),
            )
        return f"Hired {name} ({role}, {agent_type})."

    def cannot_run(self, tasks: list[str]) -> str | None:
        if not self.roster:
            return "Error: the team is empty. Hire teammates first."
        if not tasks:
            return "Error: give the team at least one task."
        if self.queue or any(t.working for t in self.roster.values()):
            return "Error: the team is still busy with an earlier run."
        return None

    def run(self, tasks: list[str], steps: list[dict], work: Work) -> Iterator[dict]:
        """Yield each report as it comes in; ends when all are reported or after RUN_SECONDS."""
        mailbox: queue.Queue = queue.Queue()
        self.queue.extend(tasks)
        for teammate in self.roster.values():
            args = (teammate, steps, work, mailbox)
            threading.Thread(target=self.work_loop, args=args, daemon=True).start()

        deadline = time.monotonic() + RUN_SECONDS
        for _ in tasks:
            try:
                yield mailbox.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                with self.lock:
                    self.queue.clear()  # too slow: nobody starts anything new
                return

    def work_loop(self, teammate: Teammate, steps: list[dict], work: Work, mailbox: queue.Queue) -> None:
        while True:
            with self.lock:
                if not self.queue:
                    return
                task = self.queue.popleft()
                teammate.working = True
            teammate.messages.append({"role": "user", "content": task})
            try:
                answer, finished = work(teammate.messages, steps, teammate.name, teammate.agent_type)
            except Exception:  # a crash fails just this task
                answer, finished = "", False
            # The loop doesn't add its final answer to the history; the next task needs it.
            teammate.messages.append({"role": "assistant", "content": answer})
            teammate.done += 1
            teammate.working = False
            with db.connect() as connection:
                connection.execute(
                    "UPDATE teammates SET messages = %s, done = %s WHERE chat_id = %s AND name = %s",
                    (Jsonb(teammate.messages), teammate.done, self.session_id, teammate.name),
                )
            mailbox.put({"name": teammate.name, "task": task, "ok": finished, "text": answer or "Not finished."})

    def status(self) -> str:
        if not self.roster:
            return "The team is empty. Hire a teammate first."
        lines = [
            f"{t.name} ({t.role}, {t.agent_type}): {'working' if t.working else 'idle'}, {t.done} tasks done"
            for t in self.roster.values()
        ]
        return "\n".join(lines + [f"{len(self.queue)} tasks waiting in the queue."])


# The live teams: their threads, queues and locks only exist while the backend runs.
teams: dict[str, Team] = {}


def get(session_id: str) -> Team:
    """The chat's team: the live one, or rebuilt idle from the teammates saved in the database."""
    if session_id not in teams:
        crew = Team(session_id)
        with db.connect() as connection:
            rows = connection.execute(
                "SELECT name, role, agent_type, messages, done FROM teammates WHERE chat_id = %s ORDER BY hired",
                (session_id,),
            ).fetchall()
        for row in rows:
            crew.roster[row["name"]] = Teammate(row["name"], row["role"], row["messages"], row["agent_type"])
            crew.roster[row["name"]].done = row["done"]
        teams[session_id] = crew
    return teams[session_id]


def delete(session_id: str) -> None:
    teams.pop(session_id, None)  # its teammates' threads just stay idle
    with db.connect() as connection:
        connection.execute("DELETE FROM teammates WHERE chat_id = %s", (session_id,))


def report_line(report: dict) -> str:
    text = " ".join(report["text"].split())
    if len(text) > REPORT_CHARS:
        text = text[:REPORT_CHARS].rstrip() + "…"
    return f"[{report['name']}] {'✓' if report['ok'] else '✕'} {text}"
