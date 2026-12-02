# Ridgeline Quote Approvals

Service that takes draft quotes from the extraction team, applies pricing from Ridgeline's read-only
reporting export and stock checks from the stock API, and routes each quote for human approval.
Built phase by phase (see `docs/PLAN.md`); this README is completed in phase 6.

## Repository

https://github.com/JustHipo/full-stack-challenge-ridgeline

## How to Run

Requires Python 3.12.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Start the mock stock API (port 8080) and the service (port 8000):

```bash
./scripts/run_mock_stock.sh
./scripts/run_api.sh
```

Process the sample drafts and write `outputs/routing_results.json` (needs the mock running):

```bash
.venv/bin/python scripts/process_samples.py --fresh
```

Or through the API: `POST /pipeline/run?fresh=true` in Swagger (http://localhost:8000/docs).

Run the tests:

```bash
.venv/bin/pytest -q
```

## Approach

Rules, traps, expected routing and every decision (tagged Juan or Claude) live in `docs/decisions.md`.
Approval rules live in `config/approval_rules.yaml`.

## Reliability

See `docs/decisions.md` (R-17, D-07 to D-10): stock calls use a timeout, exponential backoff and retries;
when retries are exhausted the quote is flagged "stock unavailable after retries", never blocked.

## Production

Completed in phase 6 (deployment diagram, monitoring, rule changes without a release, next two weeks).
