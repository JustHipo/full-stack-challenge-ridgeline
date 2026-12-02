# Plan

Seven phases, built in pairs (1+2, 3+4, 5+6, 7). Each pair ends with tests, a live check on Claude's own
ports (8100 / 8180) and database (`var/claude/`), a short report to Juan, and a commit only when Juan says so.
`juans_notes.md` is re-read before and after every phase.

### Phase 0: Repository and folder structure
**Estado**: ✅ Completado
**Archivos**: `CLAUDE.md`, `.gitignore`, `.env.example`, `requirements.txt`, `README.md`, `docs/`, `config/`, package folders.

### Phase 1: Foundation
**Estado**: ✅ Completado
Settings from env, console tracing for every function, processing clock (Central time), approval rules YAML
+ validation, reporting export loader (CSV to read-only SQLite) and repository, export age (R-14, T-13),
app store schema (quotes, lines, approvals, audit), FastAPI app with `/health` and `/system/info`.
**Archivos**:
| Archivo | Cambio |
|---|---|
| `app/core/logging.py` | `@traced` decorator (file, function, what it does) + console setup |
| `app/core/settings.py` | `RQA_*` settings, sample clock default |
| `app/core/clock.py` | Fixed/system clock in America/Chicago |
| `app/core/rules.py` | YAML rules model, validation, `select_tier` |
| `app/core/runtime.py` | Wires settings, rules, clock, reporting DB, app store |
| `app/db/reporting_loader.py`, `scripts/load_reporting.py` | CSV export to `reporting.sqlite` |
| `app/db/reporting.py` | Read-only repository (`mode=ro`), export age |
| `app/db/app_store.py` | Quotes, lines, flags, approval steps, audit tables |
| `app/api/deps.py`, `app/api/system.py`, `app/main.py` | App factory, `/health`, `/system/info` |
| `tests/test_foundation.py`, `tests/test_traced_everywhere.py` | Rules edges, clock, read-only DB, export age, OOO, trace coverage |

**Problemas encontrados**: FastAPI could not resolve postponed annotations through the `@traced` wrapper (422 "request missing").
**Soluciones aplicadas**: the wrapper now carries the function's resolved signature (`inspect.signature(eval_str=True)`).

### Phase 2: Pricing + stock client
**Estado**: ✅ Completado
Money helpers (Decimal, truncate), draft intake from `draft_quotes.json`, pricing engine (R-02 to R-06,
T-04 to T-06, T-12), stock client with timeout/backoff/retries (R-17, T-08 to T-11), reference and preview
endpoints for Swagger.
**Archivos**:
| Archivo | Cambio |
|---|---|
| `app/services/money.py` | Decimal helpers, truncation, effective discount |
| `app/services/drafts.py` | Draft schema + intake from JSON (stub) |
| `app/services/pricing.py` | Contract/list/expired, discount, totals, flags |
| `app/services/stock_client.py` | Batch calls, timeout, backoff, retries, `evaluate_stock` |
| `app/api/reference.py`, `app/api/pricing.py`, `app/api/stock.py` | Swagger endpoints |
| `tests/conftest.py`, `tests/test_pricing.py`, `tests/test_stock_client.py` | 10 drafts' totals, traps, retry behaviour |

**Problemas encontrados**: none in the logic; live run saw 2 real 503s from the mock, both recovered on retry.
**Soluciones aplicadas**: —

### Phase 3: Routing + flags
**Estado**: ✅ Completado
Tier evaluation from YAML (R-07 to R-09, T-15), backups and out-of-office (R-10, T-01, T-02), specialist
flags (R-11 to R-14).
**Archivos**:
| Archivo | Cambio |
|---|---|
| `app/services/routing.py` | Tier, primary approver, backup chain, VP without backup, four-eyes specialist pool |
| `app/services/flags.py` | Confidence, stock (not found / out / stale / unavailable), export, routing flags |
| `app/services/evaluation.py` | Price + stock + export + routing + flags for one draft, nothing stored |
| `app/api/routing.py` | `GET /drafts/{id}/evaluation` |
| `tests/test_routing.py`, `tests/test_flags.py` | Each tier, backup, VP out, two hops, pool, every flag |

**Problemas encontrados**: —
**Soluciones aplicadas**: —

### Phase 4: Duplicates + pipeline + output
**Estado**: ✅ Completado
Duplicate detection (R-15, T-03), processing pipeline that stores quotes and approval requests, audit of
system actions, `outputs/routing_results.json` (must match `docs/decisions.md` §4).

**Archivos**:
| Archivo | Cambio |
|---|---|
| `app/services/duplicates.py` | Order-independent line signature, 24 h window on `created_at` |
| `app/services/audit.py` | Append-only audit `record`, list, idempotency check |
| `app/services/pipeline.py` | Idempotent per draft, duplicates, store quote/lines/flags/steps + audit |
| `app/services/outputs.py` | `routing_results.json` in the Deliverable 1 shape |
| `app/services/quotes_view.py`, `app/api/pipeline.py` | `POST /pipeline/run`, `GET /pipeline/results`, `/quotes`, `/quotes/{id}`, `/audit` (read-only) |
| `scripts/process_samples.py` | Runs the pipeline without the server |
| `outputs/routing_results.json` | Deliverable 1 from a live run against the mock |
| `tests/test_duplicates.py`, `tests/test_pipeline_output.py` | Duplicate cases, idempotency, full expected table, human-in-the-loop |

**Problemas encontrados**: `@traced` turned the `get_session` yield dependency into a plain function, so FastAPI passed a generator instead of a session.
**Soluciones aplicadas**: `@traced` now has generator and async-generator variants.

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
