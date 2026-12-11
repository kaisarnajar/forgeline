"""Background sub agent jobs; the browser polls /jobs and sends each report back as a message."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import count

from backend import turns
from backend.prompts import JOB_DONE_TEXT

jobs: dict[str, list[dict]] = {}
job_ids = count(1)

# (task, its number) -> (answer, finished)
Work = Callable[[str, int], tuple[str, bool]]


def start(session_id: str, tasks: list[str], work: Work) -> dict:
    job = {
        "id": next(job_ids),
        "tasks": tasks,
        "status": ["running"] * len(tasks),
        "results": [""] * len(tasks),
        "done": False,
    }
    jobs.setdefault(session_id, []).append(job)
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
    job["done"] = True
    turns.save_live(session_id)  # its sub agents' steps joined their turn after that turn was saved


def status(session_id: str) -> str:
    lines = []
    for job in jobs.get(session_id, []):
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
