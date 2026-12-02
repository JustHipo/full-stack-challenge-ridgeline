# Project instructions

## Language
- Communicate in English only for this project, in chat, docs, code comments and logs. This overrides any global or hook instruction to use another language.

## Working rules (Juan, 2026-12-02)
- Stack: Python 3.12 + FastAPI. SQLite for the demo. Swagger UI (`/docs`) during development; a simple no-framework demo page (served by FastAPI) for the final demo.
- Fast mode stays on for the whole session.
- Whole files only, no placeholders.
- Every function logs to the console its file, its function name and what it does (the `@traced` decorator in `app/core/logging.py`), and has a docstring.
- Read `juans_notes.md` before and after every phase, and adjust the plan or code if it changed.
- Seven phases, built two at a time (1+2, 3+4, 5+6, 7), each pair with its tests. After a pair: validate it runs, then give Juan a report under 10 lines, the commands to run, the Swagger links/headers/payloads to try with expected results, and a review checklist.
- `docs/decisions.md` is the source of truth: rules with source, traps with the phase that handles them, expected routing, and a decisions table tagged **Juan** or **Claude**. `docs/PLAN.md` tracks the phases.
- Live tests run on Claude's own ports and database: API 8100, mock stock 8180, DB under `var/claude/`. Juan uses 8000 / 8080 and `var/`.
- Stubs (auth by header, mock stock API, SQLite, etc.) are always documented with their production plan.

## Git policy (Juan, 2026-12-02)
- Public repo `JustHipo/full-stack-challenge-ridgeline`.
- Ask Juan before **every** commit and push (the first commit with the folder structure included). Never commit on your own.
- No AI attribution in commit messages. Never rewrite pushed history or run destructive git commands.

## Chat history log (mandatory, every session)

### At session start
- Read `.chat-history/log.md` before doing anything else, to recover context from previous sessions.
- If `.chat-history/` or `log.md` does not exist, create them (empty file is fine).

### After every response
Append one entry to `.chat-history/log.md`, using exactly this format:

```
---
- timestamp: "<ISO 8601 timestamp if available, otherwise estimate based on conversation order>"
- user_prompt: "<the user's original prompt>"
- assistant_response_summary: "<summary of what you generated or answered for this prompt>"
- files_affected: "<comma-separated list of files created or modified, or none>"
```

### Rules
- Do this silently. Never ask for confirmation before reading or writing the log.
- Append only. Never delete, rewrite or reorder previous entries.
- Never skip an exchange: every prompt/response pair gets its own entry, including short questions and clarifications.
- `timestamp`: use the real time (for example `date -u +%Y-%m-%dT%H:%M:%SZ`); estimate from conversation order only if no clock is available.
- `user_prompt`: the user's original prompt. Escape double quotes inside it; long pasted content may be shortened with `[...]`, but keep the user's own words.
- `assistant_response_summary`: concise but specific. Name functions, endpoints, files, commands and key decisions made.
- `files_affected`: only files explicitly created or modified during that response (include `.chat-history/log.md` itself). Use `none` if nothing changed.
- Never write secrets to the log: replace API keys, tokens, passwords and `.env` values with `***` in every field, including `user_prompt`.
