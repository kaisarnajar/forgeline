# Working on Forgeline

Forgeline is an AI coding agent: a FastAPI backend (`backend/`) and a Next.js frontend
(`frontend/app/`). The README explains every feature. Note: `workspace/agent.md` is Forgeline's
own feature (the agent's project instructions), not instructions for working on this repo.

## Writing code

- Write simple, readable code that's easy to follow. Prefer plain loops and small functions over
  clever one-liners; split a function when it does several things.
- Use clear names, so the code explains itself without comments.
- Match the style around you: same patterns, same naming, same file layout.
- Don't add libraries unless asked; prefer the standard library.
- Remove code that nothing uses. Don't leave old code commented out.

## Comments

- Only where needed: to explain *why* (a non-obvious choice, a workaround, a gotcha), never
  *what* the code does.
- One line each. Docstrings too: one line, and only when the name doesn't already say it.

## Checking changes

- Backend: the files must import (`.venv/bin/python -c "import backend.main"`).
- Frontend: `cd frontend && npx tsc --noEmit` must pass.
- Try a change in the running app before calling it done, and say plainly what was and wasn't
  tested.
- Refactors must not change behaviour; check that the app still does the same things.

## Git

- Commit and push only when asked.
- Commit messages: one short line, no body, no `Co-Authored-By` or other attribution.
- Plain `git push` fails here; push with the GitHub CLI's login:
  `git -c credential.helper= -c 'credential.https://github.com.helper=!gh auth git-credential' push origin master`

## Explaining

- Keep explanations short and to the point; use a small example when it helps.
