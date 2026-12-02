# Ridgeline Quote Approvals

A service that takes draft quotes from Ridgeline's extraction team, prices them from the read-only
reporting export, checks stock through the stock API, and routes each one for human approval:
a quote specialist always signs off, and a regional manager or the VP approves when the discount or the
amount requires it. Nothing is ever sent to a customer, or written to SAP, without people approving it.

Rules, traps, the expected routing for the sample drafts and every decision (tagged **Juan** or
**Claude**) live in [`docs/decisions.md`](docs/decisions.md). The phase log is [`docs/PLAN.md`](docs/PLAN.md).

## Repository

https://github.com/JustHipo/full-stack-challenge-ridgeline

## How to Run

Requires Python 3.12. From the repository root:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Start the mock stock API (port 8080, 10% of calls fail with 503 on purpose) and the service (port 8000),
each in its own terminal:

```bash
./scripts/run_mock_stock.sh
./scripts/run_api.sh
```

Process the sample drafts and write `outputs/routing_results.json`:

```bash
.venv/bin/python scripts/process_samples.py --fresh
```

The same run is available as `POST /pipeline/run?fresh=true`, and from the demo page.

- Demo page: http://localhost:8000/demo (pick a user at the top, then process, review, approve)
- Swagger: http://localhost:8000/docs (send `X-User-Id`, for example `S02`, `U01`, `U04` or `U05`)

Run the tests (102: tiers, backup approver, duplicates, pricing, stock retries, roles, concurrency, and
end-to-end runs that start the real mock on a free port with 0%, 30% and 100% failures and with timeouts):

```bash
.venv/bin/pytest -q
```

The 5-minute demo script, with what to look for, is in [`docs/DEMO.md`](docs/DEMO.md).

Settings are environment variables listed in `.env.example` (all optional). `RQA_NOW` pins the clock to
the policy's reference time (2026-10-12 09:30 Central, the default); `RQA_NOW=system` uses the real clock.

## Approach

**Flow.** draft → price (reporting DB) → stock (API, with retries) → route (rules file) → flags →
stored quote with approval steps → specialist sign-off → routed approver (if any) → approved.

- **Pricing** (`app/services/pricing.py`): the customer's contract price when it is valid today, else the
  list price; an expired contract falls back to list price and flags the line. The proposed discount is
  applied on top. Routing uses the **effective** discount against list price, never the proposed one:
  DQ-24103 proposes 22% but is 26.22% effective, so it goes to the VP. Money is exact `Decimal`;
  outputs are truncated to 2 decimals (1409.856 → 1409.85).
- **Stock** (`app/services/stock_client.py`): one batch call per draft, with timeout, exponential
  backoff and retries. Out of stock everywhere, not found, and readings older than 24 h are flagged.
- **Routing** (`app/services/routing.py`): tiers come from `config/approval_rules.yaml`, first match
  wins (VP > regional manager > specialist only). The manager is the one for the customer's region. An
  out-of-office approver hands off to their backup; the chain is followed; the VP has no backup.
- **Specialist flags** (`app/services/flags.py`): extraction confidence < 0.85, stock problems, an
  expired contract, a reporting export older than 36 h.
- **Duplicates** (`app/services/duplicates.py`): same `rfq_id` and same lines (any order) within 24 h →
  `duplicate`, the original's totals, and no new quote or approval request.
- **Review** (`app/services/review.py`): approve, reject, edit. An edit (quantities, removing a line,
  the discount; never a price) re-prices from the reporting DB, re-checks stock, re-routes and restarts
  the approvals.
- **Audit** (`app/services/audit.py`): every action, with who, what, when, and before/after values.

**Where the rules live:** `config/approval_rules.yaml` (tiers and their thresholds, backup behaviour,
confidence and staleness limits, the duplicate window, display decimals). It is validated at startup.

**What is stubbed, and the production version:**

| Stub | Production |
|---|---|
| `X-User-Id` header checked against `approvers.csv` | Ridgeline SSO (OIDC/SAML): same `Identity` contract, id and role from a verified token |
| Mock stock API on localhost | Same client and contract, pointed at Ridgeline IT's API URL |
| `reporting.sqlite` rebuilt from the CSV export | Read-only connection to the reporting replica with a read-only DB user |
| SQLite app store | Postgres (a SQLAlchemy URL change) with Alembic migrations |
| Drafts read from `draft_quotes.json` | Queue or webhook from the extraction service, idempotent on `draft_id` |
| Fixed processing clock | Real clock |
| Quote editing | Implemented for quantities, line removal and discount; free-form edits are out of scope |
| Sending the approved quote | Out of scope: "approved" means ready for a person to send from SAP |

**The one decision that matters most:** route on the **effective** discount computed from the reporting
database, and never let the service approve or send anything by itself. A quote's price and its
approver are both derived from Ridgeline's own data at processing time. The specialist is always the
first human gate, and the specialist can't be the person who prepared the quote. Discounts that hide in
contract prices still reach the right approver, and nobody can move a quote along alone.

## Reliability

- **Stock API retries:** every call has a 2 s timeout. 503s, other 5xx, timeouts and connection errors
  are retried 3 times in total with exponential backoff (0.25 s, 0.5 s…), honouring
  `retry_after_seconds`, capped at 2 s. A 404 or 400 is an answer and is never retried. When retries
  are exhausted, the quote gets one flag `{line: null, "stock unavailable after retries"}` and continues:
  never blocked, never guessed. A malformed answer (bad JSON, missing fields, negative stock) counts as
  a failed attempt. A circuit breaker opens after 3 failed lookups in a row and skips calls for 30 s, so
  a dead API costs seconds, not minutes; the next call after the cool-down probes it. Tuned with
  `RQA_STOCK_*`.
- **Stale or unavailable data:** stock readings older than 24 h are flagged per line (RL107944 is 49.5 h
  old in the sample). A reporting export older than 36 h flags every quote: the sample export is
  31.5 h old, so not stale, and the age is shown in `/system/info` and on the demo page. Unknown
  customers are rejected visibly; unknown parts are flagged and not priced.
- **Duplicates:** DQ-24110 ("resubmitted after a timeout") is reported as `duplicate_of: DQ-24102`
  with no second approval request. Processing is idempotent on `draft_id`, so a re-run never doubles
  quotes or audit entries.
- **Double approvals and lost updates:** every quote has a `version`, and every update is
  `UPDATE … WHERE version = <the one I read>` (optimistic locking in the database). Two people clicking
  at once: one wins, the other gets 409 (tested with eight threads). Actions may also send
  `expected_version`.
- **No lost or half-stored quotes:** each draft is stored in one transaction. An unexpected error in one
  draft is rolled back and audited (`draft.failed`), and the batch continues; the next run processes it
  again. Two workers storing the same draft keep one copy.
- **Roles:** `X-User-Id` identifies the caller (401 without it, 403 if unknown). Only a quote specialist
  other than the preparer can give the specialist sign-off. Only the routed approver, with backups already
  applied, can approve the next step: when Tom Becker (U02) is out, Grant Holloway (U04) approves, and
  U02 is refused. Only specialists can edit.
- **Read-only boundaries:** the reporting DB is opened with SQLite `mode=ro`, so any write fails. There
  is no SAP client in the code at all.

## Production

```mermaid
flowchart LR
  subgraph Ridgeline network
    EXT[Extraction service<br/>draft quotes] -->|queue / webhook| API
    subgraph Quote Approvals service
      API[FastAPI pods<br/>behind internal LB] --> PG[(Postgres<br/>quotes, approvals, audit)]
      WK[Pipeline workers] --> PG
      API --- WK
      CFG[[approval_rules.yaml<br/>config repo / admin UI]] -->|validated reload| API
    end
    WK -->|read-only user| RDB[(Reporting DB replica<br/>nightly SAP export)]
    WK -->|HTTPS, timeout + retries<br/>circuit breaker| STK[Stock API<br/>Ridgeline IT, hourly]
    SSO[Ridgeline SSO<br/>OIDC] -->|verified identity| API
    UI[Specialists / managers / VP<br/>review UI] --> API
    API --> OBS[Metrics, logs, traces<br/>dashboards + alerts]
    SAP[(SAP on premises)] -. nightly export .-> RDB
  end
  API -.-x|never writes| SAP
```

- **Deployment and integration:**
  - Containers on Ridgeline's internal platform (or a VPC), with stateless API pods and a worker that
    consumes drafts from a queue.
  - The service reads the reporting replica with a read-only DB user and calls the stock API over HTTPS.
  - It holds no SAP credentials and has no SAP client, so it cannot write to SAP. Approved quotes are
    picked up by people (or later by a reviewed integration) to be sent from SAP.
- **Monitoring:**
  - Time from draft to approval (p50/p95, per tier and per approver) is the headline metric, since today
    it is 4 to 6 hours for 30% of quotes.
  - Queue age per approver, with an alert when a quote waits over N hours.
  - Share of quotes with specialist flags, by reason.
  - Stock API retry rate, unavailability and latency; reporting export age (alert above 36 h).
  - Duplicate rate and pipeline errors.
  - `/metrics` already computes the first version from quotes and the audit log.
- **Changing approval rules without a release:**
  - Thresholds, tiers, backups, confidence and staleness limits, and the duplicate window all live in
    `config/approval_rules.yaml`.
  - In production the file lives in a config repo (or behind a small admin page with an approver
    workflow). It is validated before it's accepted, versioned, and hot-reloaded.
  - Every quote already records the rules version and file it was routed with (`routing_explanation.rules`), so routing stays auditable after a change.
- **With two more weeks:**
  - SSO in place of the header stub.
  - Postgres and Alembic.
  - A queue-based intake from the extraction service.
  - A per-part stock cache (readings are hourly) and a shared circuit breaker across workers.
  - A rule-change admin flow with review and hot reload.
  - Notifications and escalation for quotes waiting too long (stubbed out today).
  - A proper review UI, plus load and failure testing with the real stock API.
