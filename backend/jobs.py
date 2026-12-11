"""Background sub agent jobs, saved in the database; the browser polls /jobs and sends each report back."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from psycopg.types.json import Jsonb

from backend import db, turns
from backend.prompts import JOB_DONE_TEXT

# (task, its number) -> (answer, finished)
Work = Callable[[str, int], tuple[str, bool]]


def start(session_id: str, tasks: list[str], work: Work) -> dict:
    """Save a new job, then run it in a thread; the browser sees its id on the sub agents card."""
    job = {
        "tasks": tasks,
        "status": ["running"] * len(tasks),
        "results": ["" for _ in tasks],
        "done": False,
    }
    with db.connect() as connection:
        row = connection.execute(
            "INSERT INTO jobs (chat_id, tasks, status, results) VALUES (%s, %s, %s, %s) RETURNING id",
            (session_id, Jsonb(tasks), Jsonb(job["status"]), Jsonb(job["results"])),
        ).fetchone()
    job["id"] = row["id"]
    threading.Thread(target=run, args=(job, work, session_id), daemon=True).start()
    return job


def run(job: dict, work: Work, session_id: str) -> None:
    tasks = job["tasks"]
    with ThreadPoolExecutor(len(tasks)) as pool:
        running = {pool.submit(work, task, i + 1): i for i, task in enumerate(tasks)}
        for future in as_completed(running):
            i = running[future]
            try:
                job["results"][i], finished = future.result()
            except Exception:  # a crash fails just this sub agent
                finished = False
            job["status"][i] = "done" if finished else "failed"
            save(job["id"], job["status"], job["results"])
    job["done"] = True
    save(job["id"], job["status"], job["results"], done=True)
    turns.save_live(session_id)  # its sub agents' steps joined their turn after that turn was saved


def save(job_id: int, status: list[str], results: list[str], done: bool = False) -> None:
    with db.connect() as connection:
        connection.execute(
            "UPDATE jobs SET status = %s, results = %s, done = %s WHERE id = %s",
            (Jsonb(status), Jsonb(results), done, job_id),
        )


def listing(session_id: str) -> list[dict]:
    with db.connect() as connection:
        return connection.execute(
            "SELECT id, tasks, status, results, done FROM jobs WHERE chat_id = %s ORDER BY id", (session_id,)
        ).fetchall()


def status(session_id: str) -> str:
    lines = []
    for job in listing(session_id):
        state = "finished" if job["done"] else "running"
        agents = ", ".join(f"sub agent {i + 1}: {s}" for i, s in enumerate(job["status"]))
        lines.append(f"Job {job['id']} ({state}): {agents}")
    return "\n".join(lines) or "No background jobs in this chat."


def report(job: dict) -> str:
    results = "\n\n".join(
        f"Sub agent {i + 1} ({task}):\n{result or 'Not finished.'}"
        for i, (task, result) in enumerate(zip(job["tasks"], job["results"]))
    )
    return JOB_DONE_TEXT.format(job=job["id"], results=results)


def fail_unfinished() -> None:
    """At start-up, jobs that were running have no worker left, so mark them failed for their report."""
    with db.connect() as connection:
        unfinished = connection.execute("SELECT id, status FROM jobs WHERE done = false").fetchall()
        for job in unfinished:
            status = ["done" if state == "done" else "failed" for state in job["status"]]
            connection.execute("UPDATE jobs SET status = %s, done = true WHERE id = %s", (Jsonb(status), job["id"]))


def delete(session_id: str) -> None:
    with db.connect() as connection:
        connection.execute("DELETE FROM jobs WHERE chat_id = %s", (session_id,))
