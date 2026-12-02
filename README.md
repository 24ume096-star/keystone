# Keystone: specialist procurement agents Amber can rely on

**Track 03 · Vertical Agents (Amber sub-agents).** Kaya AI India Hackathon, Edition 2.

Keystone is a suite of six procurement specialists for construction equipment packages. All six run behind one MCP server and share one set of data contracts, so each specialist's output feeds the next. Every finding cites the exact page and line, or data row, it came from. Every answer carries a confidence score and a `human_review` block that hands the call to a person when the agent isn't sure. Keystone never invents vendors, prices, model numbers or sources. It runs fully offline, so no project data leaves the machine.

```
Spec ─► requirements ─► compliance (per submittal) ─┐
Bids ──────────────────► bid leveling ◄────────────┘
                              │
             lead time (per bidder: quote × track record)
                              │
             schedule risk (CPM + Monte Carlo, per bidder scenario)
                              │
                 cross-checks ─► decision + trace
```

## The 30-second version (sample data: Project Alpha, 480 V switchgear)

```bash
pip install -e .        # Python 3.10+
keystone demo           # ~0.6 s, zero model calls → out/package_review.html
```

```
bidder      eligible        leveled             submittal   LT P50/P90 wk  exp.delay   risk-adj cost
apex        True          1,380,600              APPROVED       62.5/69.6        1 d       1,430,600
cobalt      True          1,371,600     APPROVED_AS_NOTED       72.3/79.5       20 d       2,351,600
brightline  False         1,213,250              REJECTED       57.5/61.6        0 d       1,213,250

[blocker] brightline has the lowest base price ($1,086,000) but its submittal is REJECTED (7 critical deviations).
[warning] brightline's bid does not declare 5 critical deviation(s) that its submittal shows, e.g. UL 891 offered for UL 1558.
[warning] Bid leveling alone picks cobalt ($1,371,600), but its delivery forecast adds 20 expected days of delay
          ($980,000 at $50,000/day) vs 1 day for apex.

DECISION: Award apex after the listed items are cleared.
```

Here is what happened, and why a single-purpose tool would get it wrong:
* **Brightline** has the cheapest bid. But its submittal is a **UL 891 switchboard offered for UL 1558 switchgear**, with aluminum bus, fixed breakers, no ground-fault trip and 3-cycle bracing. Its bid also hides four exclusions in a prose paragraph: freight, offloading, start-up and factory testing. Bid leveling prices those gaps, and compliance rejects the product.
* **Cobalt** looks cheapest once bids are leveled, by 0.7%. But its 63–67 week quote, read against its own delivery record, puts the switchgear past the need date. The schedule specialist turns that into **20 expected days of delay to ready-for-service**.
* **Apex** costs 0.7% more and is the right award. Keystone still lists what must be cleared before the PO, and it never awards on its own.

## The specialists

| MCP tool | Specialist | Input | Output |
|---|---|---|---|
| `extract_requirements` | Requirement extractor | CSI spec section (PDF / DOCX / TXT) | Parameter, operator, value in base units, criticality, page/line cite; the procurement scope the spec requires |
| `check_compliance` | Spec & submittal compliance | spec + submittal / data sheet | COMPLIES / DEVIATES / MISSING / NEEDS_REVIEW per requirement, citing **both** documents; APPROVED → REJECTED action |
| `level_bids` | Bid leveling | bids (+ spec, + submittals) | Scope matrix (included / excluded / qualified / silent), **hidden exclusions**, plugs with their basis, commercial risks, award recommendation |
| `predict_lead_time` | Lead-time prediction | category, rating, vendor, quote, order date | **P10/P50/P90** weeks and dates, drivers, the history rows used, whether the quote is realistic |
| `assess_schedule_risk` | Schedule & delivery risk | schedule CSV + PO register | Ranked items: need-by date, slip at P50/P90, criticality index, expected delay, warning signs, next actions; finish P50/P80/P90 |
| `check_substitutes` | Substitute / equivalence | spec + candidate data sheets | EQUIVALENT / WITH_NOTES / NOT_EQUIVALENT / INSUFFICIENT_DATA, ranked, with gaps |
| `review_package` | All of the above, composed | `project.yaml` | Decision, cross-checks between specialists, per-bidder outlook, full trace |

Each specialist also works on its own (CLI: `keystone requirements|compliance|level|lead-time|schedule|substitutes|package`). All of them speak the shared contracts in [`keystone/schemas.py`](keystone/schemas.py), exported as JSON Schema in [`schemas/`](schemas). One specialist's output is valid input to the next. For example, `level_bids` accepts `ComplianceReport`s, and `assess_schedule_risk` accepts `LeadTimeEstimate`s.

## Connect it to Amber (or any MCP client)

```bash
keystone mcp                          # stdio
keystone mcp --http --port 8765       # streamable HTTP at http://localhost:8765/mcp
```

All 7 tools publish JSON **output schemas** and return structured content. Claude Desktop config (`claude_desktop_config.json`):

```json
{ "mcpServers": { "keystone": { "command": "keystone", "args": ["mcp"] } } }
```

Then try: *"Use keystone to review /path/to/keystone/data/sample/project_alpha/project.yaml and tell me who to award."*

The HTTP API exposes the same functions: `keystone api`, then open `http://localhost:8000/` for the live HTML brief, or `/docs` for OpenAPI.

## How it avoids making things up

1. **Deterministic core, grounded by construction.** Values are parsed from the text with unit normalization (`100 kA` = `100,000 A` = `100kAIC`), and every finding carries the line it came from.
2. **Evidence must be labeled for the same parameter.** A number only counts if its own label points at the requirement's parameter. `Interrupting rating: 100 kA` can never satisfy *short-circuit current rating*.
3. **Known non-equivalents are encoded as knowledge, not guessed.** For example, UL 891 offered for UL 1558, or UL 489 offered for UL 1066. These live in [`knowledge/lexicon.yaml`](keystone/knowledge/lexicon.yaml).
4. **Conflicts are surfaced, not resolved.** Two different values for one parameter in the same submittal give NEEDS_REVIEW. When specialists disagree, the disagreement becomes a *cross-check*.
5. **Plugs are never invented.** A gap is priced from the bidder's own optional adder, or else from the median of what the *other* bidders itemized, with citations. If nobody priced it, Keystone reports it as **unpriced** and asks an estimator.
6. **Optional model layer, quarantined.** A model (Claude, OpenAI, or a local Ollama model) is consulted only for items the rules could not settle. Its output is accepted only if its quote is found verbatim in the document, and every number it reports appears in that quote. The test suite proves a fabricated quote is rejected (`test_llm_hallucinated_quote_is_rejected`).
7. **The citation verifier refuses near-misses on numbers.** "valid for 120 days" will not verify against "valid for 60 days", even though the fuzzy match is 95%.

## Accuracy on cases it has never seen

`keystone eval` generates fresh random specs, submittals and bids with planted ground truth: random values, deviations, omissions, exclusions buried in prose, adders, prices and lead times, in 3 layouts. Document tasks are scored on two phrasing pools. **DEV** wording was used while building the rules. **HOLDOUT** wording was written separately and never used for rule development. Lead time is a **temporal backtest**: each order placed from July 2025 on is predicted using only data available on its order date.

| | DEV phrasing | **HOLDOUT phrasing** |
|---|---|---|
| Compliance: requirements extracted | 100% | **83.8%** |
| Compliance: status accuracy on extracted | 99.3% | **98.6%** |
| Compliance: deviation precision | 100% | **100%** |
| Compliance: **unsafe pass rate** (says COMPLIES when it doesn't) | 0% | **0%** |
| Bid leveling: scope-cell accuracy | 100% | **93.1%** |
| Bid leveling: exclusion precision | 100% | **100%** |
| Bid leveling: hidden-exclusion recall | 100% | **53.2%** |
| Bid leveling: **missed exclusions not flagged for review** | 0% | **0%** |
| Bid leveling: base price / lead time / adder price exact | 100 / 100 / 100% | **100 / 100 / 100%** |
| Bid leveling: commercial-condition recall | 100% | **59.1%** |

| Lead-time backtest (76 orders) | Keystone | Vendor quote | Category median |
|---|---|---|---|
| P50 mean absolute error | **2.85 wks** | 5.03 wks | 6.89 wks |
| P10–P90 coverage (target 80%) | **80.3%** | n/a | n/a |

How to read this honestly:
* On new wording the rules miss things. They miss **16% of requirements and about half of buried exclusions**. But they **never pass a non-compliant item**, and **every exclusion they can't classify is flagged for a person** rather than assumed included. That failure mode is the right one: misses cost review time, not money.
* **After the first holdout run we changed two policies.** First, a scope mention with no include/exclude wording is now flagged (confidence 0.5) instead of trusted. Second, when no "base bid / total" label exists, the base price falls back to the largest firm amount, again flagged. We changed no phrase lists. Both runs are in the repo: [`eval_results_first_holdout_run.json`](eval_results_first_holdout_run.json) and [`eval_results.json`](eval_results.json).
* The lead-time interval width was chosen on a validation window (orders from Jul 2024 to Jun 2025) and then tested on later orders.
* The order history is **synthetic** (see [DATA.md](DATA.md)). The backtest proves the method recovers vendor behavior and calibrates its intervals. It does not prove real-world accuracy until you point it at a real PO history.
* The model fallback is the planned fix for holdout recall. To measure it: `KEYSTONE_LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=... keystone eval`.

## Models, cost and speed

| Mode | Models | Cost / run | Latency (measured in our dev container) |
|---|---|---|---|
| Default (rules + statistics) | **none** | **$0** | requirements ~30 ms · compliance ~5 ms · leveling 3 bids ~30 ms · lead time ~5 ms · schedule MC 2,000 runs ~20 ms · **full package review ~0.2 s** |
| + model fallback | any of: Claude (Anthropic API), OpenAI-compatible, **local open-weight via Ollama** (default `qwen2.5:14b-instruct`) | Only unresolved items are sent, so usually a few calls per document. Each run reports exact calls and tokens in `meta.models`. Set `KEYSTONE_PRICE_IN_PER_MTOK` / `KEYSTONE_PRICE_OUT_PER_MTOK` to get USD. | Adds the model's latency per unresolved item |

Configure with `KEYSTONE_LLM_PROVIDER=none|anthropic|openai|ollama` and `KEYSTONE_LLM_MODEL=...`.

## Private deployment (no data leaves the box)

The default mode makes **no network calls at all**. The whole suite works fully offline with identical results.

```bash
docker compose up                       # API on :8000 + MCP (HTTP) on :8765, offline
docker compose --profile llm up         # + local Ollama for the optional open-weight model fallback
```

## Repository map

```
keystone/
  schemas.py            shared data contracts (JSON Schema in /schemas)
  docs.py               PDF/DOCX/TXT → page+line addressed text; CSV tables with row citations
  units.py              engineering units (V, kV, A, kA, kAIC, Hz, kVA, kW, °C/°F, in/mm, lb/kg, weeks...)
  common.py             grounding verifier, run metadata
  llm.py                optional model layer (anthropic / openai / ollama), grounded-only
  knowledge/            lexicon.yaml (parameter vocabulary, standards conflicts), scope.yaml (scope taxonomy)
  agents/               requirements, compliance, bid_leveling, lead_time, schedule_risk, substitutes, package
  report.py             one-file HTML brief with hover citations
  mcp_server.py api.py cli.py service.py
  eval/                 case generators (DEV + HOLDOUT pools) and the eval runner
data/sample/project_alpha/   spec (PDF+TXT), 3 bids, 3 submittals, 2 alternates, schedule, PO register, project.yaml
data/sample/lead_time_history.csv   synthetic order history (740 orders, 5 categories, 13 fictional vendors)
data/market/lead_time_anchors.yaml  public 2025–26 lead-time ranges with source URLs
tests/                  30 tests: units, extraction, compliance, leveling, no-leakage, CPM, guardrails, MCP
scripts/                generate_history.py, make_pdfs.py, mcp_smoke_test.py
```

## Run everything

```bash
make setup      # pip install -e ".[api,dev]"
make test       # 30 tests
make eval       # accuracy on fresh cases → eval_results.json
make demo       # Project Alpha → out/package_review.html
make mcp-smoke  # launches the MCP server over stdio and calls it like Amber would
```

## Limitations (we would rather you hear them from us)

* Spec parsing expects CSI-style enumerated items (A., 1., a.). Free-prose specs fall to the model fallback, or get flagged.
* The lexicon is deepest for low-voltage switchgear. Other equipment works through the generic unit and label machinery, but needs lexicon entries to be as sharp.
* The schedule model uses calendar days and finish-to-start links. Deliveries are sampled independently, so correlated market shocks will make the real tail fatter.
* Holdout recall on buried exclusions and commercial terms is the main gap. See the accuracy section.

## Round 2 plan

The model fallback measured on HOLDOUT, both with Claude and with a local Ollama model, so the private deployment is benchmarked against the cloud. Then two more specialists: **vendor pre-qualification**, an evidence-backed scorecard from public licensing, safety and legal records; and **product discovery**, where web search candidates feed `check_substitutes`. Finally, write-back so `review_package` updates the PO register it reads.

---
Sample project, vendors and documents are fictional and were authored by the team for demonstration. See [DATA.md](DATA.md) for the provenance of every file.
