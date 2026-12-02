# Plan

Seven phases, built in pairs (1+2, 3+4, 5+6, 7). Each pair ends with tests, a live check on Claude's own
ports (8100 / 8180) and database (`var/claude/`), a short report to Juan, and a commit only when Juan says so.
`juans_notes.md` is re-read before and after every phase.

### Phase 0: Repository and folder structure
**Estado**: ✅ Completado
**Archivos**: `CLAUDE.md`, `.gitignore`, `.env.example`, `requirements.txt`, `README.md`, `docs/`, `config/`, package folders.

### Phase 1: Foundation
**Estado**: 🔄 En progreso
Settings from env, console tracing for every function, processing clock (Central time), approval rules YAML
+ validation, reporting export loader (CSV to read-only SQLite) and repository, export age (R-14, T-13),
app store schema (quotes, lines, approvals, audit), FastAPI app with `/health` and `/system/info`.

### Phase 2: Pricing + stock client
**Estado**: ⬜ Pendiente
Money helpers (Decimal, truncate), draft intake from `draft_quotes.json`, pricing engine (R-02 to R-06,
T-04 to T-06, T-12), stock client with timeout/backoff/retries (R-17, T-08 to T-11), reference and preview
endpoints for Swagger.

### Phase 3: Routing + flags
**Estado**: ⬜ Pendiente
Tier evaluation from YAML (R-07 to R-09, T-15), backups and out-of-office (R-10, T-01, T-02), specialist
flags (R-11 to R-14).

### Phase 4: Duplicates + pipeline + output
**Estado**: ⬜ Pendiente
Duplicate detection (R-15, T-03), processing pipeline that stores quotes and approval requests, audit of
system actions, `outputs/routing_results.json` (must match `docs/decisions.md` §4).

### Phase 5: API, roles, audit + start of the demo page
**Estado**: ⬜ Pendiente
List / get / approve / reject / edit (stub) quotes, `X-User-Id` roles (R-18), full audit trail (R-16),
status machine (R-20), first version of the demo page.

### Phase 6: README + production
**Estado**: ⬜ Pendiente
README with the exact headings, Mermaid production diagram, monitoring, rule changes without release, two-week plan.

### Phase 7: Tests + end to end + demo instructions
**Estado**: ⬜ Pendiente
Tests per tier, backup, duplicate, stock failures, end-to-end over the 10 drafts, finished demo page and the
demo script (what to run, what to look for).
