# Workspace

This folder is Forgeline's sandbox. The agent's tools (read, write, edit,
list, search and run commands) can only reach files inside it.

Files the agent creates here are ignored by git, so they don't show up in
Forgeline's own commits. To use a different folder, set `FORGELINE_WORKSPACE`
before starting the backend.
