# Agent Instructions

These instructions apply to every agent working in this repository. They are
not optional style preferences — follow them on every task, including small
fixes.

This repo is a collection of independent Linux apps under `apps/<app-name>/`.
Each app is independently buildable, may use a different stack (TypeScript/GTK,
Python, native tools, …), and has its own `README.md` with its build/run
instructions. Read the affected app's `README.md` and the root
[`CONTRIBUTING.md`](CONTRIBUTING.md) before changing it. Never assume one
app's tooling, commands, or conventions apply to another.

## Golden rules

1. **Always follow best coding practices** for the language and toolkit in
   use.
2. **Keep the code maintainable** — a future maintainer must be able to
   understand the change without asking the author.
3. **Always ensure test coverage** for new and changed behavior.
4. **Always test the feature manually**, end-to-end, before finishing.
   Automated tests alone are not sufficient.
5. **Verify everything before finishing** and report honestly what was and
   was not verified. Never claim something works or passes if it was not run.
6. **Always resolve all warnings and errors.** Builds, typechecks, linters,
   formatters, markdown lint, tests, runtime checks, and SonarQube/
   SonarLint findings (where configured) must finish with zero warnings and
   zero errors in the touched scope — fix the root cause. Never silence a
   check, add a suppression/ignore, or leave a warning behind to make output
   look clean. A warning/error proven pre-existing and unrelated (verified
   on unmodified code) is the only exception, and it must be reported
   explicitly instead of claiming a clean result.

## Best coding practices

- Read the surrounding code and existing helpers first; reuse them before
  writing new code or adding a dependency. Check whether the standard library
  or an existing dependency already solves the problem.
- Follow the formatting, linting, typing, and naming conventions already in
  the codebase (see `.editorconfig`, formatter/linter configs, and nearby
  files). Run the project's formatter/linter instead of hand-matching style.
- Write small, focused changes. One concern per change; no drive-by refactors
  or unrelated reformatting mixed into a fix or feature.
- Use clear, descriptive names; keep functions/modules single-purpose; avoid
  deep nesting, duplication, and overly clever code. Prefer the simplest
  solution that works — no premature abstraction or speculative generality.
- Handle errors explicitly: validate inputs, check results, and surface
  failures with useful messages. Never silently swallow errors, ignore return
  values, or leave placeholder/stub/`TODO` code in place of working behavior.
- Be safe and secure: no secrets or credentials in code, no shell/command
  injection, no unsafe parsing of untrusted input, no `sudo` at runtime, no
  absolute paths, and no writes outside the user's directories — use XDG
  paths (`$XDG_CONFIG_HOME`, `$XDG_DATA_HOME`, …) on Linux.
- Respect platform realities: desktop environment and display server
  (X11/Wayland) differences, permissions, and missing devices/files must be
  handled gracefully, not assumed away.
- Shell scripts: `bash -n` must pass; prefer `set -eu` / `set -euo pipefail`.

## Keep code maintainable

- Preserve existing public APIs, file formats, settings keys, and saved-data
  compatibility unless a change requires breaking them — and if it does,
  migrate existing user data and document the break.
- Comments explain *why* (intent, constraints, workarounds for a specific
  bug/platform quirk), not *what* the next line does. Delete comments that
  no longer match the code.
- No dead code, commented-out code, leftover debug prints/logs, or temporary
  test scaffolding in the final change.
- Keep build output and generated files out of git (root `.gitignore` plus
  per-app ignores). Review `git status`/`git diff` before finishing.
- Update documentation in the same change: the app's `README.md` (and the
  root `README.md` table) whenever behavior, dependencies, or build/run
  instructions change. A new app without working build instructions is not
  done.
- Justify any new dependency: it must be maintained, license-compatible, and
  remove more complexity than it adds. Prefer stdlib/existing deps.

## Testing and coverage — always

- Before changing code, find and run the affected app's existing checks
  (build, tests, lint, typecheck — commands are in its `README.md` or build
  files such as `package.json`/`meson.build`). Note pre-existing failures so
  they are not mistaken for regressions; verify a suspected pre-existing
  failure independently rather than assuming.
- Every new or changed behavior needs automated tests where a test harness
  exists or tests are feasible: cover the happy path, relevant edge cases,
  and error paths. New logic without tests is unfinished work.
- Bug fixes: reproduce the bug first, then add a regression test that fails
  without the fix and passes with it, where feasible.
- If an app has no test harness, do not invent a heavy framework without
  justification — add the smallest feasible automated test, or, if that is
  genuinely not feasible, state the gap explicitly in the final report and
  compensate with thorough manual testing (below). "No tests exist" is never
  a reason to skip testing.
- Test at the right level: unit tests for logic, plus real exercise of the
  feature (see next section) for anything user-facing. Do not chase coverage
  numbers with trivial/assertion-free tests.
- Re-run the full relevant test suite after the change, not only the new
  tests. Fix every failure **and warning** the change caused or exposed —
  resolve all warnings and errors before finishing (see golden rule 6),
  never by suppressing the check that reports them.
- **Markdown and Sonar — always check and resolve.** Touched Markdown:
  run markdown lint on every changed `.md` file (repo `.markdownlint*`
  config if present, else `markdownlint` defaults + `.editorconfig`)
  and fix every finding, including line-length (rewrap/reference links;
  never disable a rule to get clean output). SonarQube/SonarLint where
  configured (`sonar-project.properties`, CI job, connected mode,
  server/export available): fetch current issues for the touched scope
  (server API/export/CI results), fix all of them highest-severity first,
  then recheck to prove clean — never claim Sonar-clean without server
  data. Where Sonar is not configured (as in this repo today), state
  that explicitly and do not imply scanner coverage.

## Manual testing — always, before finishing

Automated tests passing does **not** mean the feature works. Always:

1. Build and run the affected app following its README, and actually exercise
   the changed feature end-to-end: launch/use the GUI, run the CLI command,
   start the daemon/service, click through the UI — whatever applies.
2. Test the happy path **and** relevant edge/error paths: empty or invalid
   input, missing file/device, cancel/close mid-operation, restart and
   persistence of saved state, keyboard/mouse interaction.
3. For hardware-dependent apps (e.g. HID/mouse/keyboard/fan control): if the
   hardware is unavailable, do the closest feasible verification
   (unit tests, mocks/fakes, dry-run) and state clearly in the final report
   that on-hardware verification was not done. Never claim it was verified.
4. Note the test environment when it matters: distro, desktop environment,
   and display server (X11/Wayland).

## Verify before finishing — checklist

Do not finish a task until each applicable item is checked:

- [ ] Relevant build succeeds cleanly.
- [ ] Formatter, linter, and typechecker pass with **zero warnings and zero
      errors** remaining from the change, including markdown lint on touched
      docs and Sonar findings in scope where Sonar is configured — root cause
      fixed, no suppressions added (or a pre-existing failure is proven
      pre-existing and reported).
- [ ] Automated tests pass, with new/updated coverage for the change.
- [ ] The feature was manually tested end-to-end and behaves as intended.
- [ ] `git status` / `git diff` reviewed: only intended files changed, no
      build artifacts, secrets, debug output, or unrelated edits.
- [ ] Docs/README updated if behavior, dependencies, or usage changed.

**Final report must state:** what changed, what was tested and how (exact
commands/manual steps), the results, and anything *not* tested — with the
reason. If verification was skipped or failed, say so plainly instead of
reporting success.

## Repository conventions

- One app per directory under `apps/`, `kebab-case` names.
- Linux integration (see `CONTRIBUTING.md`): valid `.desktop` file
  (`desktop-file-validate`), an icon, and install instructions in the app's
  `README.md`.
- Do not commit, push, open PRs, create branches, or create worktrees unless
  explicitly asked. Preserve the user's existing uncommitted changes; never
  revert or overwrite unrelated work.
- If asked to commit: imperative mood, scoped where it helps
  (e.g. `my-app: handle Wayland display server`), and inspect
  `git status`/`git diff`/`git log` first; stage only intended files.
