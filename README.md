# EvidenceLoop

**Understand a codebase before you change it.**

Paste a GitHub repository (or drop a ZIP). EvidenceLoop reads every file, maps how they connect, explains the
project in plain English, and points out what needs fixing, with the exact lines as proof. Nothing from the
repository is ever run.

- **Overview:** what the project is, how it's organised, where it starts, what to fix first, with a small
  preview of the map that opens the full one.
- **Map:** an Obsidian-style graph of every file and import. Hover to trace, click for details, and see everything a
  change would reach.
- **Issues:** import cycles, overly complex functions, silenced errors, untested hubs, undeclared or unpinned
  dependencies and more, ranked by how far each one spreads.
- **Files:** the code with each file's role, description, functions and complexity.
- **What is this file?** With a Google Gemini or Anthropic API key, each file also gets a short AI-written paragraph on what it does
  and what it contributes, plus the functions to read first (each checked against the real code).
- **Search and ask:** one box at the top right (Ctrl K) finds files, functions and text as you type, and answers
  lookups ("where is load_data", "what calls main", "which files use pandas") in place from the index, with no AI.
  Anything else goes to the **AI chat** (the button at the bottom right; drag it anywhere): open questions ("how is the model
  trained?") are answered with claims that each cite code; every citation is checked and each claim is marked
  verified, not enough evidence, or rejected. "Show in map" lights up the cited files. Past questions are kept
  per repository.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"              # or ".[ai]" to use it with Claude/Jev, or "." for no AI SDKs
cd web && npm install && npm run build && cd ..   # needs Node 20 or newer
python -m cli.main serve             # then open http://127.0.0.1:8000
```

Checks: `ruff check .`, `pytest -q` (offline), `npm test` and `npm run build` in `web/`.

Analyses are kept in `data/` in the project (the database and the extracted repositories). Set
`EL_DATA_DIR` to keep them somewhere else. Remove a repository from the home page's list to delete
its analysis, explanations and questions from this computer; nothing on GitHub changes.

Use `127.0.0.1` rather than `localhost`: on Windows `localhost` tries IPv6 first and adds a
noticeable delay to every request. The server only answers on this machine. Without a token,
GitHub allows 60 API requests an hour (about 30 analyses); set a `GITHUB_TOKEN` environment
variable to raise that to 5,000.

## Run with Docker

One command builds the web app and the server and starts them (Docker with Compose v2):

```bash
cp .env.example .env        # optional: add an AI key or GITHUB_TOKEN; never commit .env
docker compose up --build   # then open http://127.0.0.1:8000
```

Analyses are kept in the `evidenceloop-data` volume, so they survive `docker compose down` and
rebuilds (`docker compose down -v` deletes them). The port is published on 127.0.0.1 only. The
server runs as an unprivileged user; `git` is in the image for the sparse checkout of large
repositories, and nothing from an analysed repository is ever run. `/api/health` reports the
version, the commit (`GIT_SHA=$(git rev-parse HEAD) docker compose build`), whether AI is on and,
in demo mode, the budget left.

To try demo mode locally, set `EL_DEMO=1` in `.env` and run `docker compose up` again.

## Deploy

`EL_DEMO=1` makes a deployment safe to leave on a public URL, where anyone could otherwise spend
your AI key, fill the disk or delete what others are reading:

- At startup the benchmark's three pinned snapshots (itsdangerous, minbpe and fastapi; see
  `evaluation/benchmark/README.md`) are analysed in the background if they aren't yet, so there
  is something to browse at once. Only the first start on an empty disk waits for them (a few
  minutes; `/api/health` shows each one's state).
- New analyses: at most 500 source files, 3 an hour from one address, no "most important files"
  (scope `*`) and no uploads.
- Ask and file and function explanations share one daily budget at list prices,
  `EL_DEMO_DAILY_USD` (default 1.00). Once it is spent, AI is off until midnight UTC with a
  message saying so; lookups, the map and the code facts keep working. Explanations aren't
  written in the background, and only models with a known price are used.
- Remove and sign-in are off, and every page shows the banner "Public demo: AI answers share a
  small daily budget. Run it locally for full use."

**Render.** Fork the repository, then in the Render dashboard choose **New > Blueprint** and
pick the fork: `render.yaml` describes one Docker web service with a 5 GB persistent disk on
`/app/data`, health checks on `/api/health`, and asks for `ANTHROPIC_API_KEY` or `GEMINI_API_KEY`
(and optionally `GITHUB_TOKEN`). Render's public host name is allowed automatically
(`RENDER_EXTERNAL_HOSTNAME`), and `/api/health` shows the deployed commit.

- **Disk.** A persistent disk needs a paid instance type (the Blueprint's default, the smallest
  one). On the free type (`plan: free`, delete the `disk:` block) the files are lost whenever
  the service sleeps or restarts: the three snapshots are fetched and analysed again on each
  start, and the day's AI spending is forgotten, so the daily budget can be handed out again
  after each restart.
- **Sleep and cold start.** A free service sleeps after 15 minutes without requests. The next
  visitor waits about a minute while Render starts it (Render shows a loading page), and
  without a disk the snapshots take a few more minutes to come back. Paid instances don't sleep.
- **Visitor addresses.** The per-address limit reads the visitor from `X-Forwarded-For`
  (`EL_TRUSTED_PROXY_HOPS=1`: the last address Render's proxy added). Render doesn't document
  its proxy's headers, so check after the first deploy that the limit counts visitors
  separately. If your proxy sets a header with the visitor's address, name it in
  `EL_CLIENT_IP_HEADER` instead.

Anywhere else, run the image with `EL_DEMO=1`, a volume on `/app/data`, and
`EVIDENCELOOP_ALLOWED_HOSTS` set to the public host name (comma-separated for several).

## AI features (optional)

File explanations and open questions in Ask use a language model. Set one key before `serve`;
without one, everything else (lookups included) works the same.

| Provider | Key | Default model | Cost |
|---|---|---|---|
| Google Gemini | `GEMINI_API_KEY` (from Google AI Studio) | `gemini-3.5-flash-lite` | Free tier with daily limits |
| Anthropic Claude | `ANTHROPIC_API_KEY` | `claude-haiku-5-5` | Prepaid credits, about $0.001 per file |

If both keys are set, Claude is used unless `EL_PROVIDER=gemini`. `EL_MODEL_EXPLAIN` changes the
model. On Gemini's free tier, Google may use what is sent to improve its products; its paid tier
does not.

After an analysis the 10 most important files are explained in the background; any other file
is explained the first time it is opened. Each file's code (trimmed when large, with likely
secrets removed) and its facts are sent to the provider; "What was sent" under each explanation
says exactly what. Explanations are cached until the file changes.

An open question sends the question and up to 12 numbered pieces of code (`EL_MAX_EVIDENCE_ITEMS`)
to the answering model, then each claim and the code it cites to a judging model. One question
is capped at 60,000 tokens and $0.05 at list prices (`EL_MAX_TOKENS_PER_ASK`,
`EL_MAX_COST_PER_ASK`). A claim is verified when its citations are real and unchanged, and the
judge scores support at least 0.80, sufficiency at least 0.70 and contradiction under 0.50
(`EL_T_SUPPORT`, `EL_T_SUFFICIENCY`, `EL_T_CONTRADICTION`). These thresholds aren't calibrated yet.
`EL_MODEL_ASK` and `EL_MODEL_JUDGE` choose the models. Every call to a provider, with the exact
prompt, is logged in the `provider_sends` table.

The judge can be TypeSafe's Jev instead of the LLM: set `EL_EVALUATOR=jev` and
`TYPESAFE_API_KEY` (`EL_JEV_VERSION` pins `jev-1.13.0` or `jev-1.14.0`; default `jev-1.14.0`). Which
one should be the default, and at what thresholds, is decided by Gate A: label the cases in
`evaluation/gate_a/candidates.yaml`, then run `python -m evaluation.gate_a.run`. See
[docs/decisions/gate-a.md](docs/decisions/gate-a.md).

## Learn more

- [docs/PROJECT_GUIDE.md](docs/PROJECT_GUIDE.md): how it works, concepts, safety, adding a rule.
- [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md): what's built and what comes next.

## License

MIT. See [LICENSE](LICENSE).
