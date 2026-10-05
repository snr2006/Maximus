# MAXIMUS — Agent Instructions

## Context Preservation (CRITICAL)

`Maximus/docs/PROJECT_STATE.md` is the project save state.

- **Start of every session:** read `Maximus/docs/PROJECT_STATE.md` first to sync with the
  current architecture and resume exactly where we left off.
- **End of every successful code generation, task, or phase completion:** before finishing
  your response, update `Maximus/docs/PROJECT_STATE.md` with:
  1. **Current Status** — what was just built or fixed.
  2. **Architecture Changes** — new files, functions, dependencies, or database schemas.
  3. **Next Immediate Step** — exactly what to build next in the roadmap.

## Project Basics

- Code lives in `Maximus/`. Run from there: `python3 -m app.main`
- Python standard library only so far (no external dependencies).

## Documentation Maintenance (CRITICAL)

- **After every completed change:** update `README.md` in the same task whenever the
  change affects user-facing behavior, setup, configuration, commands, architecture, or
  the roadmap. Keep it accurate even when no other documentation change seems necessary.
