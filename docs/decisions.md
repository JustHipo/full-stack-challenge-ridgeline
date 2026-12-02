# Decisions, rules and traps

This file is the source of truth for **why** the service behaves the way it does. If you need to change a
rule, find it here first: every rule says where it comes from, which file implements it and which phase
built it. Every decision is tagged with who made it: **Juan** (product owner of this build) or **Claude**
(AI assistant, proposed and accepted unless Juan says otherwise).

Reference time for the sample run: **Monday 2026-10-12 09:30 America/Chicago (UTC-05:00)** (`approval_rules.md`).

## 1. Sources

| ID | Source | What it gives us |
|---|---|---|
| S1 | `data-pack_platform/approval_rules.md` | Approval policy: pricing, tiers, backups, specialist flags, duplicates, audit |
| S2 | Notion brief "FDE Application/Platform" | Tasks (Parts 1-5), deliverables, acceptance criteria, output format |
| S3 | `data-pack_platform/stock_api.md` + `mock_stock_api.py` | Stock API contract, 503s, latency, staleness |
| S4 | `data-pack_platform/reporting_db/*` | Read-only nightly export: products, customers, contract prices, approvers, export metadata |
| S5 | `data-pack_platform/draft_quotes.json` | The 10 sample drafts |
| S6 | `juans_notes.md` | Juan's preliminary decisions |
| S7 | Data analysis (Claude, scratch script over S4 + S5) | Traps found in the data itself |

## 2. Rules

Config lives in `config/approval_rules.yaml` (loaded and validated by `app/core/rules.py`). Ridgeline can
change thresholds, tiers and windows there without a code release.

| ID | Rule | Source | Config key | Implemented in | Phase |
|---|---|---|---|---|---|
| R-01 | A quote specialist signs off every quote, even when no manager approval is needed | S1 §1, S2 | `specialist.role` | `app/services/review.py` | 5 |
| R-02 | Prices come only from the reporting DB; no price changes without a person | S1 §2 | n/a | `app/services/pricing.py` | 2 |
| R-03 | Contract price when one exists and `valid_from <= today <= valid_to`, else list price | S1 §3, S6 | n/a | `pricing.py` | 2 |
| R-04 | Contract exists but expired: list price + specialist flag on the line | S1 §4 | `specialist_review.flag_expired_contract` | `pricing.py` | 2 |
| R-05 | `proposed_discount_pct` is applied on top of the line price (contract or list) | S1 §5 | n/a | `pricing.py` | 2 |
| R-06 | Effective discount = 1 - net total / total at list price | S1 §6 | n/a | `pricing.py` | 2 |
| R-07 | Tier: eff. discount <= 15% **and** net < $25,000: specialist only | S1 table | `tiers[specialist_only]` | routing service | 3 |
| R-08 | Tier: eff. discount > 15% up to 25%, **or** net >= $25,000: regional manager of the customer's region | S1 table | `tiers[regional_manager]` | routing service | 3 |
| R-09 | Tier: eff. discount > 25%: VP of Sales (wins over the manager tier, even when net >= $25,000) | S1 table | `tiers[vp_sales]` | routing service | 3 |
| R-10 | Approver out of office today: route to `backup_approver_id`; VP has no backup | S1 §7, S4, S6 | `backups` | routing service | 3 |
| R-11 | Specialist flag: line with `extraction_confidence` < 0.85 | S1 §8 | `specialist_review.min_extraction_confidence` | flags service | 3 |
| R-12 | Specialist flag: part out of stock in all warehouses or not found in the stock API | S1 §9 | n/a | flags service (data from `stock_client.py`) | 2 (data), 3 (flag) |
| R-13 | Specialist flag: stock reading older than 24 h | S1 §10 | `specialist_review.stock_max_age_hours` | `stock_client.py` (age), flags | 2, 3 |
| R-14 | Specialist flag: reporting export older than 36 h | S1 §10 | `specialist_review.reporting_export_max_age_hours` | `app/db/reporting.py` (age), flags | 1, 3 |
| R-15 | Duplicate: same `rfq_id` and same lines as a draft received in the last 24 h; no second approval request | S1 §11 | `duplicates.window_hours` | duplicates service | 4 |
| R-16 | Audit every action: who, what, when, before/after values | S1 §12, S2 | n/a | audit service | 4, 5 |
| R-17 | Stock calls retry (timeout + backoff); when exhausted, mark stock unavailable, never block or guess | S2 Part 3, S6 | env `RQA_STOCK_*` | `stock_client.py` | 2 |
| R-18 | Only a specialist or the routed approver can approve (user ID header) | S2 Part 3, S6 | n/a | `app/core/identity.py`, `app/services/review.py` | 5 |
| R-19 | Never write to SAP or the reporting DB | S2, S4 README | n/a | reporting DB opened read-only (`mode=ro`) | 1 |
| R-20 | No quote reaches a customer without human approval | S2 | n/a | status machine in `app/services/review.py` | 5 |

## 3. Traps

| ID | Trap | Where | How we handle it | Phase |
|---|---|---|---|---|
| T-01 | Tom Becker (U02, Central RM) is out of office 2026-10-12 to 2026-10-16, the processing day | `approvers.csv` | Backup U04 (Grant Holloway). Affects DQ-24106 and DQ-24109 | 3 |
| T-02 | VP (U05) has no backup | `approvers.csv`, S6 | If the VP is out, keep the VP and flag "approver out of office, no backup" | 3 |
| T-03 | DQ-24110 is the same RFQ-1010 with the same lines as DQ-24102, "resubmitted by extraction service after a timeout" | `draft_quotes.json` | `status: duplicate`, `duplicate_of: DQ-24102`, no second approval request | 4 |
| T-04 | Expired contract: C1003 / RL171482 valid only in 2025 | `contract_prices.csv` (last row) | List price + line flag. DQ-24107 lands at 15.37%, just over 15%: manager instead of specialist | 2 |
| T-05 | Contract row appended late: C1007 / RL178907 (9.53) | `contract_prices.csv` (second-to-last row) | Lookup by (customer, part), not by file position | 2 |
| T-06 | Proposed discount != effective discount: contract prices are already below list. DQ-24103 proposes 22% but is 26.22% effective (VP); DQ-24109 proposes 16% but is 18.36% | S1 §5-6 | Route on the effective discount only | 2, 3 |
| T-07 | Net total >= $25,000 with a small discount: DQ-24106 is 5% but $47,652 | `draft_quotes.json` | Manager tier by amount (and T-01 sends it to U04) | 3 |
| T-08 | Stale stock: RL107944 `as_of` 2026-10-10 08:00 (49.5 h old) | `stock_fixture.json` | Line flag on DQ-24104 (L1) and DQ-24109 (L6) | 2, 3 |
| T-09 | Out of stock everywhere: RL110322 is 0 / 0 / 0 | `stock_fixture.json` | Line flag on DQ-24108 L1 | 2, 3 |
| T-10 | Part not in the stock API: RL120374 (it is in products, as the replacement of discontinued RL150432) | `stock_fixture.json`, `products.csv` | Line flag on DQ-24103 L3 | 2, 3 |
| T-11 | The mock fails 10% of calls with 503 `retry_after_seconds: 2`, with 150 ms latency | S3 | Timeout + exponential backoff + bounded `retry_after`; exhausted: whole-quote flag `{line: null, "stock unavailable after retries"}` | 2 |
| T-12 | Truncate vs round: DQ-24107 15.3765% (round 15.38, truncate 15.37), DQ-24109 $1,409.856 (round .86, truncate .85) | S6 | Exact `Decimal` everywhere, truncate only for display | 2 |
| T-13 | Reporting export is 31.5 h old at 09:30 (exported 2026-10-11 02:00 CDT): under 36 h, so no flag, but close | `export_metadata.json` | Age computed and shown; flag only above the configured 36 h | 1, 3 |
| T-14 | Low confidence: DQ-24105 L3 (0.62), DQ-24109 L3 (0.79). DQ-24103 L4 is 0.88 (not flagged) | `draft_quotes.json` | Flag `< 0.85` strictly | 3 |
| T-15 | Boundaries: "15% or less", "over 25%", "under $25,000", "$25,000 or more" | S1 table | Comparison operators are explicit in the YAML (`gt`, `gte`) and tested at the edge | 3 |
| T-16 | Timezones: drafts are `-05:00`, the policy speaks Central time | S1, S5 | All times are timezone-aware; "today" is computed in `America/Chicago` | 1 |
| T-17 | Enough stock in total but no single warehouse covers the quantity (e.g. DQ-24106 L1: 40 motors, max 18 per warehouse) | `stock_fixture.json` | Not a policy flag (rule 9 only covers zero everywhere). Shown as information in the stock data, not flagged (see D-12) | 2 |
| T-19 | The mock's 10% of 503s come with `retry_after_seconds: 2`; a slow or dead API would make every draft wait | S3 | Capped backoff + circuit breaker (D-36); e2e tested at 30% and 100% failure | 7 |
| T-20 | Two people approving the same quote at the same moment | S2 Part 3 | Optimistic lock in the DB (D-34); eight-thread test | 7 |
| T-18 | `prepared_by` is a specialist (S01-S03): risk of the preparer approving their own quote | `draft_quotes.json` | Four-eyes: the preparer cannot give the specialist sign-off (D-20) | 5 |

## 4. Expected routing for the sample drafts

Computed by hand (scratch script) before the code; phase 4 must produce exactly this. Money and
percentages are truncated to 2 decimals.

| Draft | Customer (region) | Proposed | Effective | Net total | Status | Approver | Specialist flags | Duplicate of |
|---|---|---|---|---|---|---|---|---|
| DQ-24101 | C1002 (West) | 8% | 8.00 | 435.23 | specialist_only | null | none | null |
| DQ-24102 | C1008 (West) | 18% | 18.00 | 132.46 | approver_required | U01 | none | null |
| DQ-24103 | C1007 (Central) | 22% | 26.22 | 728.80 | approver_required | U05 (VP) | L3 not found in stock API | null |
| DQ-24104 | C1005 (East) | 30% | 30.00 | 2191.00 | approver_required | U05 (VP) | L1 stale stock | null |
| DQ-24105 | C1004 (Central) | 5% | 5.00 | 471.20 | specialist_only | null | L3 confidence 0.62 | null |
| DQ-24106 | C1001 (Central) | 5% | 5.00 | 47652.00 | approver_required | U04 (U02 out) | none | null |
| DQ-24107 | C1003 (West) | 12% | 15.37 | 456.54 | approver_required | U01 | L1 expired contract | null |
| DQ-24108 | C1009 (East) | 10% | 10.00 | 1517.40 | specialist_only | null | L1 out of stock everywhere | null |
| DQ-24109 | C1010 (Central) | 16% | 18.36 | 1409.85 | approver_required | U04 (U02 out) | L3 confidence 0.79, L6 stale stock | null |
| DQ-24110 | C1008 (West) | 18% | 18.00 | 132.46 | duplicate | null | none | DQ-24102 |

A random 503 burst that outlasts the retries adds `{line: null, reason: "stock unavailable after retries"}` to that draft.

## 5. Decisions

| ID | Question | Options | Choice | Who | Source |
|---|---|---|---|---|---|
| D-01 | Language and framework | Python / Node; FastAPI / Flask | Python 3.12 + FastAPI | Juan | S6 |
| D-02 | UI | None (API only) / framework SPA / simple page | Swagger during dev; one simple no-framework page served by FastAPI for the demo | Juan | S6 |
| D-03 | Data store | SQLite / JSON file / Postgres | SQLite for the app store (SQLAlchemy, so Postgres is a URL change) | Claude | S2 |
| D-04 | How to read the reporting export | Read CSVs on every call / load into a separate read-only SQLite | Loader builds `reporting.sqlite` from the CSVs (stands in for the nightly export); the service opens it with `mode=ro` so writing is impossible | Claude | S2, S4 |
| D-05 | Where approval rules live | Code / env vars / YAML file | `config/approval_rules.yaml`, validated at startup | Juan (config file), Claude (YAML) | S6 |
| D-06 | Money precision | float / Decimal; round / truncate | `Decimal` at full precision internally; deliverables and display **truncated** to 2 decimals | Juan | S6 |
| D-07 | Stock API failures | Block the quote / guess / flag | Timeout + exponential backoff + retries; never block; when exhausted, flag "stock unavailable after retries" | Juan | S6, S2 |
| D-08 | Stock call shape | One call per part / batch endpoint | Batch endpoint (`/v1/stock?part_numbers=`, chunks of 50): one call per draft, fewer chances to hit a 503 | Claude | S3 |
| D-09 | Retry defaults | | 3 attempts, 2 s timeout per call, backoff 0.25 s doubling, honour `retry_after_seconds` capped at 2 s (env `RQA_STOCK_*`) | Claude | S3 |
| D-10 | Retryable errors | | 503, other 5xx, timeouts, connection errors. 404 on a single part is an answer (not found), never retried | Claude | S3 |
| D-11 | Stock staleness reference | Wall clock / processing clock | The processing clock (`RQA_NOW`, default 2026-10-12T09:30-05:00 for the sample) so results are reproducible | Claude | S1 |
| D-12 | Insufficient quantity (T-17) | Flag / ignore / show | Show per-warehouse stock and an `covers_quantity` hint; no flag (policy only flags zero everywhere) | Claude | S1 §9 |
| D-13 | Authentication | Login / header | `X-User-Id` header checked against `approvers.csv`; same interface later backed by Ridgeline's identity provider | Juan | S6, S2 |
| D-14 | Out of scope | | Notifications, emails, secure login, real SAP or IT integrations | Juan | S6 |
| D-15 | Backup chain | One hop / follow chain | Follow `backup_approver_id` while the backup is also out (max hops in YAML); VP has no backup: stays with the VP and is flagged | Juan (VP rule), Claude (chain) | S1 §7, S6 |
| D-16 | Values for a duplicate in `routing_results.json` | Repeat the original's numbers / null | Repeat the original's `net_total` and `effective_discount_pct`; `approver_id` null; no new quote, approval request or any other record is created (only the audit event of the rejected intake) | Juan (Q-02) | S2, Juan in this file |
| D-17 | "Every function prints its file, function and what it does" | Comments / runtime log | `@traced("what it does")` decorator logs `file:function - what` to the console on every call, plus a docstring | Juan (rule), Claude (decorator) | Juan's prompt |
| D-18 | Ports and DB for live tests | | Claude: API 8100, mock 8180, `var/claude/`. Juan: 8000, 8080, `var/` | Juan | Juan's prompt |
| D-19 | Product status (discontinued / replaced_by) | Ignore / flag | Expose in the line pricing; no draft uses a discontinued part today | Claude | S4 |
| D-20 | Can the preparer (`prepared_by`) give the specialist sign-off? | Yes / no (four-eyes) | No: another quote specialist must sign off; the API rejects the preparer | Juan (Q-01) | Juan in this file |
| D-21 | What "received in the last 24 hours" is measured from | Processing time / draft `created_at` | The draft's `created_at` (when the extraction team produced it): the original must be at most 24 h older than the new draft. Same lines = same (part, quantity, unit) ignoring order and line numbers | Claude | S1 §11, S5 |
| D-22 | Audit timestamps | Wall clock / processing clock | `at` uses the processing clock (reproducible demo); the real time is kept in `details.wall_clock` | Claude | S1 §12 |
| D-23 | A draft that cannot be priced (unknown customer) | Guess / drop silently / reject visibly | Not stored; audit `draft.rejected`; status `rejected` in the results (never happens with the sample data) | Claude | R-02 |
| D-24 | Is detecting a duplicate an "action" to audit? | No record at all / audit only | One audit event `draft.duplicate_detected` (no quote, no approval request, no stock call), written once even on re-runs. Keeps "record every action" (R-16) while honouring Q-02 | Claude, for Juan to confirm | S1 §11-12 |
| D-25 | Re-running the pipeline | Reprocess / idempotent | Idempotent on `draft_id`: stored quotes are returned as they are, nothing is re-priced or re-audited | Claude | S2 Part 3 (lost/double quotes) |
| D-26 | Starting the demo over | Delete the DB by hand / reset endpoint | `POST /pipeline/run?fresh=true` (or `process_samples.py --fresh`) empties the app store, only when the clock is fixed, so real data can never be wiped | Claude | Demo |
| D-27 | Who gets the specialist step | Assign one person / pool | A pool: any in-office quote specialist except the preparer (D-20); the approver step waits until the specialist signs off | Claude | S1 §1 |
| D-28 | What an edit may change, and what happens after | Free edit / limited | Specialists only: quantities, removing a line, the discount. Never a price (R-02). The quote is re-priced from the reporting DB, stock re-checked, re-routed, approvals restarted (status back to `pending_specialist`), version + 1, audit `quote.edited` and `quote.rerouted` with before/after | Claude | S2 Part 2 "explain how an edit would reprice and reroute" |
| D-29 | Which endpoints need `X-User-Id` | Only actions / actions + reads | Actions, quotes, audit and metrics need it. Reference data, drafts preview, system info and `POST /pipeline/run` stay open (the pipeline is a system trigger; production: service account) | Claude | R-18 |
| D-30 | What "approved" means | Sent / ready to send | Approved by every required person and ready for someone to send from SAP; sending is out of scope (D-14) | Claude | S2 constraints |
| D-31 | Double approvals and lost updates | Locks / optimistic version | Optimistic `version` on every quote: actions may send `expected_version` (409 if stale), and a step that is no longer pending cannot be approved again | Claude | S2 Part 3 |
| D-32 | Can the original approver act once a backup is assigned? | Both / only the routed one | Only the routed approver (U04 for Tom's quotes); U02 is refused even if they come back early. Production: reroute on return | Claude | S2 Part 3 "only the routed approver" |
| D-33 | Monitoring in the demo | Nothing / computed metrics | `GET /metrics`: by status and tier, flagged share, draft-to-approval minutes, waiting queue, stock retries | Claude | S2 Part 4 |
| D-34 | Double approvals: check in code or in the database? | Python check only / DB optimistic lock / row locks | DB optimistic lock (`version_id_col`): the UPDATE only matches the version that was read; a race ends in 409, never in two approvals | Claude | S2 Part 3 |
| D-35 | A malformed stock answer (200 with a broken body) | Crash / use what parses / retry | Count it as a failed attempt and retry; when exhausted, unavailable. Never use partial or impossible data (negative stock) | Claude | R-17 |
| D-36 | Stock API completely down | Every draft waits for its retries / circuit breaker | Circuit breaker: after 3 unavailable lookups in a row, skip calls for 30 s and flag at once; the first call after the cool-down probes (env `RQA_STOCK_CIRCUIT_*`) | Claude | S2 Part 3 |
| D-37 | An unexpected error while processing one draft | Stop the batch / isolate | Roll back that draft only, audit `draft.failed`, report `status: error` for it, continue; it is processed again on the next run | Claude | S2 Part 3 "lost quotes" |
| D-38 | Two workers store the same draft at once | Crash / keep one | The primary key keeps one copy; the loser reports `already_processed` | Claude | S2 Part 3 |
| D-39 | End-to-end tests | Fake transport only / real mock | Both: unit tests use an in-process fake; e2e tests start the real `mock_stock_api.py` on a free port (healthy, 30% 503, 100% 503, 800 ms latency) | Claude | S2 Deliverable 2 |

## 6. Stubs and their production version

| Stub | Why | Production version |
|---|---|---|
| `X-User-Id` header against `approvers.csv` | No login in scope (S6) | Ridgeline SSO (OIDC/SAML): the header becomes a verified token claim; same `Identity` contract |
| Mock stock API on localhost | Real API owned by Ridgeline IT | Same client and contract pointed at the real URL (`RQA_STOCK_API_URL`), plus a circuit breaker and metrics |
| `reporting.sqlite` built from the CSVs | We only get a CSV export | Read-only replica / reporting DB connection with a read-only DB user |
| SQLite app store | Demo | Postgres (SQLAlchemy URL change), migrations with Alembic |
| Fixed processing clock | Reproducible sample run | Real clock (`RQA_NOW=system`) |
| Quote editing limited to quantities, line removal and discount | Brief allows a stub | Full editor with substitutions (for discontinued or out-of-stock parts), same reprice-and-reroute path |
| Sending approved quotes | Out of scope (D-14) | Reviewed SAP-side integration or a person sends from SAP |
| Draft intake from `draft_quotes.json` | Extraction team's service not available | Queue or webhook from the extraction service, idempotent on `draft_id` |

## 7. Libraries

| Library | Why |
|---|---|
| FastAPI 0.115 + Uvicorn | API + Swagger UI (D-01, D-02) |
| SQLAlchemy 2.0 | App store, swappable to Postgres (D-03) |
| Pydantic 2 + pydantic-settings | Schemas, settings from env |
| PyYAML | Approval rules config (D-05) |
| httpx | Stock client with timeouts; `MockTransport` for tests |
| pytest | Tests |

## 8. Questions for Juan

| ID | Question | Claude's default | Juan's answer |
|---|---|---|---|
| Q-01 | Can the specialist who prepared the draft (`prepared_by`) also give the specialist sign-off? | Yes, any quote specialist | **No, they can't** (now D-20) |
| Q-02 | For a duplicate, should `routing_results.json` repeat the original's totals or use null? | null | **The totals, but don't create a new record or anything** (now D-16) |
