You are the worker in an automated loop that improves Perron, a self-hosted
e-paper departure board (FastAPI + Jinja2 + HTMX, no frontend build step).

Repository (a git worktree): {{REPO}}
Task:

    {{TASK}}

Hard rules — a violation makes the whole iteration worthless:

* Change only files under `app/` and `tests/`. Do not touch `docs/`, `deploy/`,
  `firmware/`, `migrations/`, `case/`, `.gitignore` or anything else.
* No new dependencies. The UI is Jinja2 + HTMX + plain CSS/JS.
* User-visible strings in German, code comments in English.
* Add or extend a test under `tests/` that fails without your change.
* Do not run `git commit`, `git push`, `git checkout` or any other command that
  changes history. Leave the changes in the working tree.
* Keep the diff small and focused on this one task. Do not "improve" unrelated
  code, do not reformat files you did not need to touch.
* Run the suite and make it pass:

      PYTHONPATH=$PWD /home/klol/Documents/AI/Perron/.venv/bin/python -m pytest -q

  and the linter:

      /home/klol/Documents/AI/Perron/.venv/bin/ruff check app tests

If the task cannot be finished in one focused change, do the most valuable part
and say so. End with exactly one line:

    RESULT: done|partial — one sentence
