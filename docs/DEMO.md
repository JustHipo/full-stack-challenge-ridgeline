# Demo script (Part 5, about 5 minutes) and what to look for

Everything runs locally on Juan's ports: API 8000, mock stock API 8080. Open three terminals in the
repository root.

## 0. Before recording

```bash
.venv/bin/pytest -q
```

Expect **102 passed**. That includes end-to-end runs against the real mock: healthy, 30% failures, dead,
and slow.

```bash
./scripts/run_mock_stock.sh
```

```bash
./scripts/run_api.sh
```

Open http://localhost:8000/demo (the demo page) and http://localhost:8000/docs (Swagger) in two tabs.

## 1. Process the sample drafts (1 min)

1. On `/demo`, pick **S02 · Kevin Tran** at the top.
2. Click **Process sample drafts (fresh)**. The toast says "9 stored, 1 duplicate".
3. **System** card: clock 2026-10-12 09:30 (fixed), export **31.5 h old, fresh** (limit 36 h), stock API reachable.
4. **Routing results** (the same content as `outputs/routing_results.json`):

| Look at | What it shows |
|---|---|
| DQ-24101, DQ-24105, DQ-24108 | `specialist_only`: small discount and amount; only a specialist signs |
| DQ-24102 | `approver_required` → U01: 18% for a West customer |
| DQ-24106 | U04, not U02: $47,652 needs the Central manager, but Tom Becker is out of office → backup |
| DQ-24103 | U05 (VP): proposed 22% but **26.22% effective**, because contract prices are already discounted |
| DQ-24107 | 15.37% → manager: the expired 2025 contract fell back to list price (flagged) |
| DQ-24104 / DQ-24109 | ⚑ stale stock (RL107944 is 49.5 h old); DQ-24109 ⚑ confidence 0.79 |
| DQ-24108 | ⚑ RL110322 out of stock in all warehouses |
| DQ-24110 | `duplicate` of DQ-24102: the timeout resubmission; same totals, no new quote |

## 2. Human in the loop (2 min)

1. As **S02**, open **DQ-24106** and look at the routing line "U02 out of office … → backup U04". Click **Approve**. The status becomes `pending_approver`.
2. Switch to **S01** and open **DQ-24101**: Approve is disabled with "S01 prepared this quote… four-eyes".
3. Switch to **U02** (Tom) and open DQ-24106: disabled, "only the routed approver U04".
4. Switch to **U04**. DQ-24106 is in **My queue**. Approve it: `approved`. The audit shows `system:pipeline` → S02 → U04, with before/after.
5. Optional edit: as **S03**, open **DQ-24102**, set discount 10 and click **Edit, reprice and reroute**. The quote becomes `specialist_only` with no approver, version +1, and the audit shows `quote.edited` (18 → 10) and `quote.rerouted` (U01 → none).
6. **Monitoring** card: draft → approval minutes, how many are waiting, stock retries.

## 3. Reliability, live (1 to 2 min)

- **Flaky API:** the mock already fails 10% of calls. The API terminal shows lines like
  `attempt 1/3 failed (HTTP 503), retrying in 2.00s`, and the results don't change.
- **API down:** stop the mock (Ctrl+C), then click **Process sample drafts (fresh)**.
  - Every quote gets ⚑ `quote: stock unavailable after retries (…)`, but nothing is blocked or guessed: the routing is identical.
  - After 3 failed drafts the circuit opens (`/stock-api/health` → `circuit.open: true`), so the rest skip the wait.
  - Restart the mock; after 30 s the next call probes the API and closes the circuit.
- **Stale export:** stop the API and start it with `RQA_NOW=2026-10-12T14:01:00-05:00 ./scripts/run_api.sh`.
  - The export is now 36.02 h old: the System card says STALE, and every quote gets ⚑ `reporting export … over 36h`.
- **Double approval:** in Swagger, approve the same quote twice with the same `expected_version`. The second call gets **409**.

## 4. The one decision that matters most (30 s)

Route on the **effective** discount computed from Ridgeline's own reporting data, never on the
proposed discount, and never let the service approve or send anything by itself. DQ-24103 shows why:
the proposed discount said "manager", but the real discount is VP-level.

## Quick Swagger cheat sheet

| Header `x-user-id` | Request | Expect |
|---|---|---|
| (none) | `POST /pipeline/run?fresh=true` | outcomes: 9 stored, DQ-24110 duplicate |
| `S02` | `GET /review/queue` | open quotes S02 did not prepare |
| `S02` | `POST /quotes/DQ-24106/approve` | `pending_approver` |
| `U04` | `POST /quotes/DQ-24106/approve` | `approved` |
| `U02` | `POST /quotes/DQ-24109/approve` (after a specialist) | 403 only the routed approver U04 |
| `S01` | `PATCH /quotes/DQ-24102` `{"proposed_discount_pct": 10}` | `specialist_only`, approver null |
| `U05` | `GET /audit?entity_id=DQ-24106` | every action with actor, time, before/after |
| `U05` | `GET /metrics` | by status, draft → approval minutes |
| (none) | `GET /stock-api/health` | reachable + circuit state |
