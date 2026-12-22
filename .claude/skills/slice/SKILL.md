---
name: slice
description: The workflow for one slice of work in Brog's Travel Guide, from plan to cleanup after merge. Use when starting, continuing or finishing a feature, fix or docs slice, or when Daniel says "plan it", "start it", "push it" or "merged".
---

# One slice, start to finish

Each step waits for Daniel where it says so. Never skip ahead.

## 1. Plan, then wait
- For code slices, draft the plan with the planners (skip them for docs or config slices):
  - One area only: `backend-planner`, `frontend-planner` or `infra-planner`.
  - Several: `backend-planner` first, then `frontend-planner` and/or `infra-planner` with its
    **Contract** in their prompts.
  - If one ends with **Questions for** another, ask that planner (resume it with SendMessage
    if it already ran), then resume the first with the answers. One round only; anything still
    open goes to Daniel as a decision.
  - Merge the drafts into one plan, keeping their sources and cost notes.
- Read what you need (and the `plans/` file if the slice belongs to a larger effort), then show
  a short plan: what changes, which files, what's left for later slices, anything risky (schema
  change, re-ingest, new AWS resources, deploy order), and a rough **line estimate** (real code,
  and tests and docs apart). Real code well over about 400 lines: split it first.
- For slices touching the backend's data or retrieval, infra, the cost guards, or more than one
  area, run the `plan-reviewer` agent on the draft plan. Skip it for small UI or docs slices.
  - If planners wrote the draft, review is a conversation between plan-reviewer and the
    planners, which you relay (resume each with SendMessage):
    - Send each finding to the planner its **For:** line names. It answers yes, partly or no,
      with reasons, and gives its revised plan.
    - Send the answers and the revised plan back to plan-reviewer. It replies to each answer
      (convinced, or not and why) and raises anything new the changes bring.
    - Repeat until only low findings remain: at most **3 sends** to the planners, and
      plan-reviewer replies after each (the third included). Fold any last low findings in
      yourself, and mark them in the table as folded in, including any a planner said no to.
  - Show the plan with a table: finding, planner's answer, reviewer's reply, by round.
    Anything still unsettled goes to Daniel as a decision, with both sides.
  - Without planners, fold the findings into the plan yourself, noting which changed it.
- Stop and wait for a yes. If Daniel changes the plan, show the new plan unless the change is
  trivial.
- Once approved, if the slice belongs to a `plans/` file, write the approved plan and the
  review findings (with what was done about each) into that slice's section and set its status
  to "in progress".

## 2. Branch
- From an up-to-date `main`: `git checkout main && git pull --prune`, then
  `git checkout -b <type>/<short-name>` (`feature/`, `fix/`, `docs/`, `chore/`).

## 3. Implement
- Keep to the plan. Add or update tests for any behaviour change.
- Quick targeted runs are fine (`uv run --directory backend pytest tests/test_x.py`,
  `ruff check` on a file). Leave the full suites to release-checker.
- Update `README.md`, `docs/development.md`, `.env.example`, `infra/terraform.tfvars.example` and
  `CLAUDE.md` when what they describe changes.
- A new check or a new part of the project adds its job to `.github/workflows/pr-checks.yml`
  and its ecosystem to `.github/dependabot.yml` in the same slice.
- A significant design choice gets a record in `docs/decisions/` (or supersedes one), with the
  index updated.

## 4. Review with code-reviewer (code slices only)
- Skip this for docs or config-only slices.
- Run the `code-reviewer` agent on the branch. Show its findings as a table: number, category
  and severity, file, finding, and a recommendation (fix now, skip, or later slice) with a
  one-line reason.
- Daniel triages them (for example "Fix 1 to 5, 6 goes to the backlog"); apply exactly what he
  chose, and add any "later" items to the `plans/` file or `BACKLOG.local.md`.
- After each fix, look for code it makes redundant (an older check, a helper or import nothing
  uses now, a test or test helper that only covered removed code) and remove it in the same
  change. Say what was removed when reporting the fixes.

## 5. Check with release-checker
- Skip this when every changed file is docs or config (`*.md`, `docs/`, `.gitignore`,
  example files): the pre-commit hook runs the secret scan anyway.
- Otherwise run the `release-checker` agent before every commit. Fix anything it reports and
  run it again. Report the verdict and the test counts.
- If CI then fails on the PR, read the failing job, fix it on the same branch and push again.

## 6. Commit (after Daniel says to, usually "push it")
- The pre-commit hook (`.githooks/pre-commit`) runs `scan_secrets.py` and only lets the commit
  through on `CLEAN`. If `git config core.hooksPath` isn't `.githooks` in this clone, run
  `py -3 -I scripts/scan_secrets.py` by hand first; it must end in `CLEAN`.
- Stage files by name, never `git add -A`. Never stage `plans/`, `*.local.md`,
  `.mcp.json` or `.claude/settings.local.json`.
- Write the message to a file in the scratchpad and commit with `git commit -F <file>`: a title
  that describes the change (no milestone numbers), then optionally a blank line and a few short
  bullets. No Co-Authored-By line.

## 7. Push and open the PR
- `git push -u origin <branch>`.
- Write the PR body to a scratchpad file (from release-checker's draft when it ran): **only a
  short bullet list** of what changed. It pre-fills the squash commit on `main`, so no Checks
  list, no "Generated with Claude Code" line, no Co-Authored-By line and no per-file list.
  Add a deploy-order bullet only when the backend API and the front end or infra both changed.
  Report what the checks found to Daniel in the chat instead.
- `gh pr create --base main --title "<title>" --body-file <file>`. If `gh` isn't installed or
  signed in, print a pre-filled compare link instead
  (`https://github.com/danielbrog/travel-rag-assistant/compare/main...<branch>?expand=1&title=…&body=…`,
  URL-encoded with Python's `urllib.parse.urlencode`).

## 8. Daniel deploys, tests and merges
- Infra changes: Daniel runs `terraform plan` and `terraform apply`. Tell him what `plan`
  should show (from infra-planner's report) and remind him of the deploy order if it matters.
- Daniel tries it and squash-merges on GitHub.

## 9. Clean up (after "merged")
- Note the last commit Daniel tested: `git rev-parse HEAD` on the branch.
- `git checkout main && git pull --prune`.
- `git diff --stat <tested commit> main` must be empty. If it isn't, show what differs and stop.
- `git branch -D <branch>`, and delete the remote branch if GitHub didn't.
- Mention any later slices that came out of this one.
- If the slice belongs to a `plans/` file, set its status to merged (with the PR number) and add
  any new slices or open questions there; otherwise update `BACKLOG.local.md`.
