---
name: code-review
description: How to review code for problems. Use when asked to review, check or audit code or a file.
---
# Reviewing code

1. Read every file you review with read_file first. Never review code you haven't read.
2. Check it for:
   - Correctness: wrong logic, off-by-one errors, unhandled edge cases (empty input, None, zero).
   - Security: unsafe input handling, secrets in code, shell or SQL built from strings.
   - Performance: needless repeated work, slow loops over large data.
   - Readability: unclear names, long functions, duplicated code.
   - Error handling: errors that are swallowed or crash the program.
   - Testing: important behavior with no test.
3. Report each issue as: `file:line` - severity (Critical, Warning or Suggestion) - the issue - the fix.
4. End with a one-line summary: how many issues of each severity. If there are none, say so.
5. Don't change any file unless the user asks you to fix the issues.
