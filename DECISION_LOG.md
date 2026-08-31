# Decision Log

## Key assumptions

**"Masked" values are relative, not literal, currency.** Both files label monetary/quantity columns "Masked" — I assumed this means figures have been deliberately obfuscated (scaled/perturbed) for confidentiality while preserving relative relationships, not that they're real INR amounts. The agent is instructed to treat and present them as relative business metrics rather than claiming precision it doesn't have.

**Column titles are the contract between monday.com and the agent.** Rather than hardcoding monday.com column IDs (which are opaque, board-specific strings), the normalizer matches on column *title* text (e.g. `"Quantities as per PO"`). This makes setup reproducible by anyone re-importing the same spreadsheets with the same headers, at the cost of being fragile if someone renames a column in monday.com later — an acceptable trade for a project this size.

**The row that leaked the spreadsheet's own header into the data is noise, not a real deal.** In `Deal_funnel_Data.xlsx`, one row's values equal the column titles themselves (a header row that got imported as an item). I assumed this is an artifact of the export/import process, not an actual deal named "Deal Status," and filter it out — but I log that it happened rather than silently swallowing it, since a real "phantom item" bug in someone's board should be visible somewhere.

**"This quarter" / relative time references are resolved against the agent's own clock**, not a business fiscal calendar. Skylark's actual fiscal year isn't specified anywhere in the assignment, so I didn't guess one; the system prompt gives the model today's date and lets it ask if a fiscal-year assumption would materially change the answer.

**Read-only was taken literally.** The agent never writes to monday.com — no status updates, no comments, nothing. "Prepare data for leadership updates" (below) is interpreted as *producing a summary the founder copies out*, not as the agent posting anywhere on their behalf, which also sidesteps a whole class of write-permission and audit-trail questions a 6-hour project shouldn't be making assumptions about.

## Trade-offs chosen, and why

**Tool-calling over text-to-SQL / letting the model see raw rows.** I considered dumping normalized board data into the prompt directly. Rejected: token cost scales with board size, it invites the model to eyeball-aggregate (error-prone and unauditable), and it makes "don't hardcode monday.com data" harder to demonstrate. Tool-calling means the model requests a specific, filterable aggregation and every number in its answer traces back to a plain Python function with its own unit tests — I can verify the *math* is right independent of whether the *prose* is good.

**A short in-process cache instead of always hitting the API live.** A single chat turn (e.g. "compare mining vs. powerline pipeline and revenue") can trigger four or five tool calls. Without caching, that's four or five monday.com round-trips per user message, which is slow and risks rate limits. A 120-second cache keeps the agent responsive across one line of questioning while still being close enough to live that "dynamic, not hardcoded" holds — and any function can force a refresh if freshness ever matters more than speed.

**Groq/Llama instead of a paid API key.** The assignment didn't require a specific model; I picked a free-tier provider with solid tool-calling support so the hosted demo has zero ongoing cost and no one needs to hand me a paid credential to grade it. The trade-off is Llama 3.3 70B is a notch below GPT-4-class models on nuanced disambiguation — acceptable here since the tool functions (not the model) own the actual business logic and correctness.

**In-memory sessions/cache, no database.** For a single-instance free-tier deployment this is simpler and sufficient. It means conversation history and cached board data reset on redeploy or restart, and it won't scale past one instance without moving to Redis — a known, deliberate limit for a 6-hour prototype, not an oversight.

**Normalizer handles the specific messiness observed in these two files**, not messiness in general. I didn't build a generic "detect and fix any possible spreadsheet problem" engine — I looked at the actual data (blank close dates, mixed-unit quantity strings, typo'd status values, the header-leak row, wildly inconsistent null rates per column) and wrote targeted handling plus a mechanism (`DataQualityReport`) for surfacing whatever wasn't handled, rather than pretending every edge case is covered.

## How I interpreted "prepare data for leadership updates"

I treated this as: *the agent can, on request, assemble the numbers and framing a founder would want in a board/leadership update* — pipeline health by sector, revenue/collections/receivables, delivery risk (overdue or stuck work), and an explicit data-quality caveat section — and hand back a short, structured brief rather than a wall of numbers. This is implemented as `leadership_update_brief()` (the underlying numbers, guaranteed correct and live) plus a system-prompt instruction telling the model how to turn that into board-ready prose (short headers, no filler, caveats not buried). I didn't build a separate "export to slides/doc" feature — the chat answer *is* the leadership update, copy-pasteable as-is — since scope and time favored making the underlying numbers trustworthy over polishing an output format nobody asked for explicitly.

## What I'd do differently with more time

Move session state and the board cache to Redis so the service can scale past one instance and survive restarts without losing context. Add a lightweight eval set (a fixed list of founder-style questions with expected tool calls/ranges) to catch regressions in prompt or tool-schema changes, rather than relying on manual spot-checks. Add basic auth in front of `/api/chat` before sharing the link widely. Extend the normalizer with a confidence score per cleaned field (not just null-or-not) so the agent could say "medium confidence" on a fuzzy-parsed date. Finally, I'd validate the fiscal-year/quarter assumption directly with a founder instead of defaulting to calendar quarters, since that's the one place a wrong silent assumption could visibly mislead a real business answer.
