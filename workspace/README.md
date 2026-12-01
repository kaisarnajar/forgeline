# Workspace

This folder is Forgeline's sandbox. The agent's tools (read, write, edit,
list, search and run commands) can only reach files inside it.

If this folder has an `agent.md` file, its contents are sent to the model
with every message, as instructions for your project (like `CLAUDE.md` for
Claude Code).

Files the agent creates here are ignored by git, so they don't show up in
Forgeline's own commits. To use a different folder, set `FORGELINE_WORKSPACE`
before starting the backend.
