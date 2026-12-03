import { Task } from "./types";

// Shows `backticks` in plan steps as inline code (they aren't rendered as Markdown).
export function withInlineCode(text: string) {
  return text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part));
}

// A task list (the plan, or the sub agents): a spinner while running, ✓ or ✕ once done.
export default function PlanCard({ title, tasks }: { title: string; tasks: Task[] }) {
  const done = tasks.filter((task) => task.status === "done").length;
  return (
    <>
      <div className="plan-title">
        <strong>{title}</strong>
        <span>
          {done} of {tasks.length} done
        </span>
      </div>
      <ol className="plan-tasks">
        {tasks.map((task, i) => (
          <li key={i} className={`plan-task ${task.status}`}>
            <span className="plan-icon">{task.status === "done" ? "✓" : task.status === "failed" ? "✕" : ""}</span>
            <span>{withInlineCode(task.text)}</span>
          </li>
        ))}
      </ol>
    </>
  );
}
