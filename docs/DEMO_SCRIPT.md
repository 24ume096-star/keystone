# 5-minute demo video: shot list

Record at 1080p. Use a terminal with a large font, plus a browser. Say the numbers out loud; judges remember them.

| Time | Screen | Say |
|---|---|---|
| 0:00–0:25 | Title card, then the folder with the spec PDF, 3 bids, 3 submittals, the schedule CSV | "A data-center team has to buy 480-volt switchgear. Three bids, three submittals, a schedule, and a 50,000-dollar-a-day delay penalty. That usually takes an estimator, an engineer and a scheduler most of a week. Keystone is the specialist bench Amber calls for it." |
| 0:25–0:55 | `keystone demo`: show the terminal table (0.6 s, zero model calls) | "Six specialists, one MCP server, under a second, fully offline. Here's the punchline: the cheapest bid is rejected, the cheapest *leveled* bid is wrong, and the recommendation is the one that's 0.7% more expensive." |
| 0:55–1:50 | Open `out/package_review.html`. Scroll to the bid matrix. Hover Brightline's red **hidden** cells to show the cited prose sentence. | "Brightline buried four exclusions in a paragraph: freight, offloading, start-up and factory testing. Keystone finds them, cites the line, and prices each gap from what the other bidders itemized. Where nobody priced it, it says *unpriced* instead of inventing a number." |
| 1:50–2:30 | Compliance card for Brightline: UL 891 vs UL 1558, LSI vs LSIG, 3 vs 30 cycles; hover the citations into both documents | "Their submittal is a UL 891 switchboard offered as UL 1558 switchgear, and their bid never declared it. Every finding cites the spec line *and* the submittal line." |
| 2:30–3:15 | Lead-time cards: Cobalt's quote vs its P10–P90 bar, plus the drivers | "Cobalt is cheapest after leveling. But its own delivery record says it lands 7 weeks later than quoted, and that's a range, not a guess. We backtested this: 2.85 weeks error against 5 for taking the vendor's word." |
| 3:15–3:50 | Schedule section: GEN-2 at rank 1 with warning signs and actions; finish P50/P80 | "Critical path plus 1,500 Monte Carlo runs. Cobalt adds 20 expected days to ready-for-service, about a million dollars. And the agent noticed something nobody asked about: the generators haven't sent an update in 43 days and their promise date has already moved twice." |
| 3:50–4:25 | Claude Desktop (or any MCP client) calling `check_compliance` / `review_package` live | "This is how Amber uses it: every specialist is an MCP tool with a published output schema, citations, a confidence score, and a `human_review` block when it isn't sure." |
| 4:25–4:55 | `keystone eval` output | "We don't ask you to trust a demo. Fresh random cases, wording the rules never saw: zero unsafe passes, zero unflagged missed exclusions, 100% precision. Recall on new wording is where we still have work to do, and we report it." |
| 4:55–5:00 | README badge row / repo URL | "Keystone. Specialists Amber can rely on." |

Before recording: `make setup && make test && make demo`, then open the HTML once to warm the browser.
