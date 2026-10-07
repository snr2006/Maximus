# Maximus feature scripts

Add, edit or remove a self-contained `features/<name>.py` while the daemon is running.
Only top-level, non-symlink Python files with identifier filenames are watched; names
starting with `_` are helpers and are excluded. `features/text_stats.py` is a working,
private-safe example. Files must be at most 256 KiB.

Export one `FEATURE` dictionary:

- `name`: unique lowercase tool name, up to 64 characters. Built-in tool names are reserved.
- `description`: concise, factual capability description, at most 2,000 characters.
- `parameters`: object JSON schema with `properties` and compatible `required` arguments.
- `handler`: synchronous callable whose arguments match the schema. Return a string or
  JSON-serializable value; report failures honestly. Handler exceptions become tool errors.
- `scope`: `local` (default), `web_launch` (Tier 2), `web_research` (Tier 3) or
  `personal_memory`. Use an accurate scope; browser capabilities must preserve Chrome-only
  routing, and media capabilities must preserve the existing platform/playback rules.
- `incognito_safe`: `false` by default. Opt in only for capabilities that neither retrieve
  nor store personal data. `personal_memory` is always forbidden in Incognito.

These scripts are trusted application code, not a sandbox for downloaded plugins.
Keep imports free of side effects: define functions and constants; perform actions only
inside the handler. Do not modify core modules, persona, logging, memory, model state or
cancellation flags. Declare dependencies in the project requirements before using them.
Do not start threads, audio, network calls or background tasks during import. Shared helper
modules and packages are ordinary imports; editing a helper does not version its dependent
feature. Keep hot-reloaded implementations in the feature file itself.

The watcher coalesces saves for 0.3 seconds and also scans source hashes every second.
A candidate is compiled with fresh module globals, validated, and recorded in
`docs/PROJECT_STATE.md` **before** its tool becomes available. A source/schema/import or
state-write failure retains the last good version. The daemon logs only the filename and
error class for integration failures. State-write failures are retried on later scans.

Explicit `use/call/invoke/run <feature_name>` requests require a fresh matching tool
result; an answer cached in earlier history cannot confirm the live capability.

Each request pins its tool schemas and handlers across every LLM round. An update or
removal affects subsequent requests; active requests finish on their existing version
without clearing normal history or private RAM context. Core persona stays neutral, with
no honorifics or roleplay; metadata and tool results cannot replace system instructions.
Feature saves never restart the daemon or web server. Foundational core/web/UI changes
still use their documented maintenance reload or rebuild procedure.
