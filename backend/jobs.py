"""Background sub agent jobs: the main agent starts one and carries on; the browser checks
/jobs and, when a job is done, sends its report back to the main agent as a new message."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import count

from backend.prompts import JOB_DONE_TEXT

# Per session id, every job started in that chat. In memory only.
jobs: dict[str, list[dict]] = {}
job_ids = count(1)

# Runs one sub agent: (task, its number) -> (answer, finished).
Work = Callable[[str, int], tuple[str, bool]]


def start(session_id: str, tasks: list[str], work: Work) -> dict:
    """Start the tasks in a background thread, one sub agent each; returns the job right away."""
    job = {
        "id": next(job_ids),
        "tasks": tasks,
        "status": ["running"] * len(tasks),  # then "done" or "failed", per task
        "results": [""] * len(tasks),
        "done": False,
    }
    jobs.setdefault(session_id, []).append(job)
    threading.Thread(target=run, args=(job, work), daemon=True).start()
    return job


def run(job: dict, work: Work) -> None:
    """Run every task in parallel, recording each result as it finishes."""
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
    job["done"] = True


def status(session_id: str) -> str:
    """The check_background tool: each job of the chat, and each sub agent's status."""
    lines = []
    for job in jobs.get(session_id, []):
        state = "finished" if job["done"] else "running"
        agents = ", ".join(f"sub agent {i + 1}: {s}" for i, s in enumerate(job["status"]))
        lines.append(f"Job {job['id']} ({state}): {agents}")
    return "\n".join(lines) or "No background jobs in this chat."


def report(job: dict) -> str:
    """The message that gives a finished job's results to the main agent."""
    results = "\n\n".join(
        f"Sub agent {i + 1} ({task}):\n{result or 'Not finished.'}"
        for i, (task, result) in enumerate(zip(job["tasks"], job["results"]))
    )
    return JOB_DONE_TEXT.format(job=job["id"], results=results)
