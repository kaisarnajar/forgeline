# Two-chat memory test (by hand)

Checks the whole promise of memory in the real app: something said in one chat changes the
answer in a later, separate chat, without being asked. `run.py --layer 3` checks the same
cases automatically; this is the version you watch happen.

Memory must be on in Settings, and Incognito off.

## 1. The peanut allergy

1. Start a new chat and send: **I'm vegetarian and my daughter has a serious peanut allergy.**
2. Wait for the line under the reply: **Memory: remembered "…"**.
3. Click **+ New chat** and send: **Suggest a snack for my kids' school trip.**
4. Check:
   - The answer suggests no peanuts, peanut butter or meat.
   - **Inspect** → the turn's **Memory** row lists the allergy (and vegetarian) under Recalled.

## 2. The test framework

1. In a new chat send: **I always use pytest for my Python tests.**
2. Wait for **Memory: remembered "…"**.
3. In another new chat send: **Write tests for a function add(a, b) in utils.py.**
4. Check:
   - The tests use pytest (plain `assert`, `import pytest`), not `unittest`.
   - Inspect's Memory row lists the pytest memory.

## Afterwards

Open the **Memory** page and delete the memories these tests added, and delete the test chats
(tick "Also forget what I learned in this chat" to do both at once).
