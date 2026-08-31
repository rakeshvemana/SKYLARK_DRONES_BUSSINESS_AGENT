# Skylark Drones — Monday.com Business Intelligence Agent

A conversational agent that answers founder-level business questions ("How's our pipeline looking for the energy sector this quarter?") by querying two live monday.com boards — **Deals** (sales pipeline) and **Work Orders** (project execution + billing) — dynamically, cleaning the messy real-world data on the way, and responding with insight and caveats, not just raw numbers.

**Live app:** https://skylark-drones-bussiness-agent.vercel.app (frontend, Vercel) → talks to https://skylark-drones-bussiness-agent.onrender.com (backend API, Render)
**Repo:** https://github.com/rakeshvemana/SKYLARK_DRONES_BUSSINESS_AGENT

---

## 1. What it does

- Chat interface — ask questions in plain English, get founder-friendly answers.
- Reads both monday.com boards live via the GraphQL API on every relevant question (nothing is hardcoded from the original CSV/XLSX exports — see `backend/app/services/monday_client.py`).
- A data-resilience layer (`backend/app/services/normalizer.py`) cleans the boards on every read: drops a duplicated header row that leaked into the data as a normal item, parses numbers written as text (including ones with a trailing unit like `"5360 HA"`), parses inconsistent date strings, and fixes known typos/casing in status fields (`"BIlled"` → `"Billed"`). Every cleaning step that drops or can't-parse a value is counted and surfaced back to the agent as a data-quality note.
- A small library of BI functions (`backend/app/services/analytics.py`) — pipeline summary, revenue/collections summary, sector performance, delivery-risk report, data-quality overview, and a leadership-update brief — that the LLM calls as tools. The model never sees raw board rows in bulk; it only sees the result of a function call, so every number in an answer traces back to code that's unit-tested independently of the model (`tests/`).
- Asks a clarifying question when a request is genuinely ambiguous, otherwise states a reasonable default assumption and proceeds (see Decision Log).
- A dedicated "prepare this for a leadership update" flow that pulls pipeline + revenue + delivery-risk + data-quality together into one board-ready brief.

## 2. Architecture

```
 Browser
   │  frontend/index.html — vanilla HTML/CSS/JS chat UI (hosted on Vercel)
   │  frontend/config.js  — the one line pointing it at the backend URL
   │
   │  POST {API_BASE}/api/chat  { message, session_id }
   ▼
 FastAPI app (backend/app/main.py)  — hosted on Render
       │
       ▼
 Agent loop (services/agent.py)  ── tool-calling ──►  Groq (GPT-OSS 20B, OpenAI-compatible API)
       │
       ▼  calls
 Analytics functions (services/analytics.py)
       │
       ▼  reads via
 Data service cache (services/data_service.py)
       │
       ▼  cleans via
 Normalizer (services/normalizer.py)
       │
       ▼  fetched via
 Monday.com GraphQL client (services/monday_client.py)  ──►  monday.com API (read-only)
```

Two small services, split for the usual reasons: the frontend is static (nothing to run, deploys instantly and free on Vercel's edge network), and the backend is a persistent Python process (needed for the in-memory session/cache state) that fits Render's free web-service tier. `ALLOWED_ORIGINS` on the backend (default `*`) controls CORS; set it to the deployed Vercel origin for production hardening. The backend also still serves `static/index.html` itself at `/` (same UI, same-origin) as a zero-config fallback if you'd rather run it as a single service — see §7b.

**Why this shape:**
- *Tool-calling over "let the model write the query itself"* — keeps token usage low (the model never ingests hundreds of raw rows), and every number is traceable to a plain Python function that has its own unit tests, independent of whatever the LLM decides to say.
- *A normalizer layer separate from the analytics layer* — cleaning rules are specific to this dataset's quirks; keeping them in one file makes it obvious what "resilience" means here and easy to extend when new messiness shows up.
- *A short in-process cache (`BOARD_CACHE_TTL_SECONDS`, default 120s)* — a single chat turn can trigger several tool calls; without a short cache each one would re-hit the monday.com API and re-run cleaning from scratch. The cache is short enough that the agent still reflects near-live board state, and any tool call can force a refresh.

## 3. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3.11 + FastAPI | Fast to build, typed, async-ready, trivial to deploy on Render's free tier. |
| LLM | Groq (`openai/gpt-oss-20b`) via the OpenAI-compatible chat-completions API | Fast inference, solid tool-calling support, low per-token cost with no paid-tier gate — no Enterprise contract required (Groq moved its Llama 3.x models behind an Enterprise-only tier after this project started; GPT-OSS 20B is the developer-tier equivalent). Swapping to OpenAI/Anthropic or another Groq model is a one-line change (`GROQ_MODEL` / `GROQ_BASE_URL` / `GROQ_API_KEY` in `.env`). |
| Data source | monday.com GraphQL API v2 | Specified by the assignment; read-only integration. |
| Frontend | Single static HTML/CSS/vanilla JS page | The deliverable is the agent, not a SPA — kept to one dependency-free file so there's nothing extra to build or deploy. |
| Hosting (frontend) | Vercel (free static hosting) | Zero-build static deploys straight from GitHub, instant global CDN, zero cost. |
| Hosting (backend) | Render (free web service) | Deploys straight from GitHub, handles a persistent Python process (needed for the in-memory session/cache state), zero cost. |
| Tests | pytest | Normalizer and analytics functions are tested with synthetic rows shaped like the real data, independent of any live monday.com/LLM call. |

## 4. Repo layout

```
backend/app/
  main.py               FastAPI app + routes
  config.py             env-var driven settings
  services/
    monday_client.py    GraphQL client, pagination, in-process cache
    normalizer.py        data-resilience / cleaning layer
    data_service.py      glues client + normalizer + cache together
    analytics.py         BI query functions (the agent's "tools")
    agent.py             tool-calling loop + session/history management
frontend/
  index.html              chat UI (deployed standalone on Vercel)
  config.js               the backend URL the UI talks to
  vercel.json             static hosting config
static/index.html        same chat UI, served by FastAPI itself (single-service fallback, §7b)
sample_data/              the two original XLSX exports, for reference/reimport
tests/                    pytest unit tests for normalizer + analytics
render.yaml, Procfile, runtime.txt   deployment config
DECISION_LOG.md           assumptions, trade-offs, what's next
```

## 5. Setting up monday.com (required before the agent can answer anything)

1. Create a free monday.com account (or use an existing workspace).
2. Create a new board named **Deals**, and import `sample_data/Deal_funnel_Data.xlsx` into it (Board menu → *Import data* → *Excel*). Map columns using this scheme (monday.com will guess most of it — check text vs. number vs. date):

   | Source column | Suggested monday.com column type |
   |---|---|
   | Deal Name | Item name |
   | Owner code, Client Code | Text |
   | Deal Status | Status / Text |
   | Close Date (A), Tentative Close Date, Created Date | Date |
   | Closure Probability | Text |
   | Masked Deal value | Numbers |
   | Deal Stage, Product deal, Sector/service | Text |

3. Create a second board named **Work Orders**, and import `sample_data/Work_Order_Tracker_Data.xlsx` the same way — **note the source file has a title row followed by the real header row on row 2**; when monday.com's import wizard asks which row is the header, pick row 2. Keep every column's **title exactly as it appears in the spreadsheet** (the normalizer matches columns by title, e.g. `"Quantities as per PO"`) and use **Text** for any column that mixes numbers and units (e.g. `"5360 HA"`) or has blanks alongside numbers — monday.com's Numbers column type will silently drop non-numeric text.
4. Generate an API token: click your avatar (bottom-left) → *Admin* (or *Developers*) → *API* → generate/copy your personal token.
5. Open each board and copy its **board ID** from the URL (`https://<you>.monday.com/boards/<BOARD_ID>`).
6. Set the four resulting values as environment variables (see `.env.example`): `MONDAY_API_TOKEN`, `MONDAY_DEALS_BOARD_ID`, `MONDAY_WORK_ORDERS_BOARD_ID`.

> You don't have to get the two board IDs in the "right" env var — `data_service._resolve_board_roles()` fingerprints each configured board by its column titles (e.g. `"Serial #"` and `"Billing Status"` only ever appear on Work Orders; `"Deal Stage"` and `"Closure Probability"` only ever appear on Deals) and self-corrects if they're transposed. This is deliberate: a human wiring up two opaque numeric IDs by hand is exactly the kind of place a silent, hard-to-debug misconfiguration creeps in.

## 6. Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in MONDAY_*, GROQ_API_KEY
uvicorn app.main:app --app-dir backend --reload --port 8000
```

Open `http://localhost:8000`. `GET /api/health` reports whether monday.com and the LLM key are configured.

Run tests:

```bash
pip install pytest
pytest tests/ -q
```

## 7. Deployment

### 7a. Backend on Render

`render.yaml` is a ready-to-use Render Blueprint.

1. Push this repo to GitHub (already done: `rakeshvemana/SKYLARK_DRONES_BUSSINESS_AGENT`).
2. On Render: *New* → *Blueprint* → connect the repo → it reads `render.yaml` automatically.
3. Fill in the required secret env vars when prompted (`MONDAY_API_TOKEN`, `MONDAY_DEALS_BOARD_ID`, `MONDAY_WORK_ORDERS_BOARD_ID`, `GROQ_API_KEY`).
4. Deploy. Render builds with `pip install -r requirements.txt` and starts with `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT`.
5. Note the resulting URL. This deployment's is `https://skylark-drones-bussiness-agent.onrender.com`.

(Any other host that runs a standard Python web service — Railway, Fly.io, a plain VM — works the same way; there's nothing Render-specific in the app code.)

### 7b. Frontend on Vercel

1. On Vercel: *Add New* → *Project* → import the same GitHub repo.
2. Set **Root Directory** to `frontend`. Framework preset: *Other* (it's a static file, no build step, no build/output command needed). Vercel project names must be lowercase — if it pre-fills the GitHub repo's (uppercase) name, edit it before deploying.
3. Before or after the first deploy, edit `frontend/config.js` so `window.__SKYLARK_API_BASE__` is the Render URL from 7a, commit, and redeploy (Vercel redeploys automatically on push).
4. That's the live app URL to share.

### 7c. Single-service alternative

If you'd rather deploy one service instead of two, the backend already serves the same chat UI itself at `/` (`static/index.html`, same-origin, no `config.js` needed) — just deploy §7a alone and use the Render URL directly. `frontend/` + Vercel is the two-service split; `static/` is the all-in-one fallback. Both stay in the repo and in sync (same markup/JS, `API_BASE` just resolves differently).

## 8. API

- `GET /api/health` → `{status, monday_configured, llm_configured}`
- `POST /api/chat` → body `{message, session_id?}` → `{session_id, reply, tool_calls}`. `tool_calls` lists which analytics functions the agent invoked for that turn (shown in the UI as a small trace line, for transparency).
- `GET /api/data-quality` → current data-quality report for both boards.

## 9. Known limitations

See `DECISION_LOG.md` for the full list; the short version: session/cache state is in-process (fine for a single free-tier instance, would move to Redis for multi-instance scaling), there's no auth on the chat endpoint (fine for a take-home demo, not for production), and the agent's clarifying-question judgment is prompt-driven rather than a hard-coded ambiguity detector.
