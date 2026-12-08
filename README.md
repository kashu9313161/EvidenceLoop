# EvidenceLoop

**Paste a GitHub repository and get a map of how its files connect, a plain-English overview, ranked issues with the exact lines as proof, and answers whose every citation is checked against the code. Nothing from the repository is ever run.**

| | |
|---|---|
| ![Overview: a one-sentence summary of itsdangerous, key numbers, how the code is organised and a preview of the map](docs/images/overview.png) | ![Map: the itsdangerous dependency graph with the files that import exc.py traced in yellow](docs/images/map.png) |
| **Overview.** What the project is, how it's organised, what to fix first. | **Map.** Every file and import. Hover to trace, click for details. |
| ![Issues: an import cycle between 9 fastapi files, why it matters, what to do and the import lines in each file](docs/images/issues.png) | ![Ask: "what calls derive_key" answered with three claims, each marked verified and citing the line](docs/images/ask.png) |
| **Issues with evidence.** Ranked by reach, each with the lines that prove it. | **Ask with verified claims.** Each claim cites code; each citation is checked. |

<sub>Screenshots of the running app at 1440px: pallets/itsdangerous at `672971d` (Overview, Map, Ask) and fastapi/fastapi at `05e6df7` (Issues). The Ask example is a lookup, answered from the index with AI turned off.</sub>

## What it does

- **Understand an unfamiliar repository in minutes.** A one-sentence summary, how the code is organised, where it starts and which files matter most, all from one pasted URL.
- **See what a change would break.** An interactive map of every file and import; one click lights up everything that depends on a file.
- **Know what to fix first.** Import cycles, functions too complex to follow, swallowed errors, untested hubs, undeclared or unpinned dependencies and more, ranked by how far each one spreads, each shown with the exact lines.
- **Ask questions and trust the answers.** Lookups ("what calls derive_key") are answered from the index with no AI. Open questions get claims that each cite code; a claim is marked verified only if its citations are real and unchanged and an evaluator agrees the code supports it.
- **Analyse big or messy repositories safely.** It decides what to read before downloading anything, skips datasets, model weights and virtual environments, works at a pinned commit, and never runs the repository's code.

## Architecture

```mermaid
flowchart TB
    subgraph Analysis
        direction LR
        A[GitHub URL,<br/>ZIP or folder] --> B[Ingestion<br/>preflight, then<br/>fetch only source]
        B --> C[Parse<br/>syntax trees, imports,<br/>calls, full-text index]
        C --> D[Report and graph<br/>roles, areas,<br/>issues with evidence]
    end
    subgraph Ask
        direction LR
        R[Retrieval<br/>lookups from the index,<br/>or an evidence package] --> M[Answer<br/>claims that cite<br/>evidence ids]
        M --> V[Verification<br/>id, path, line range,<br/>text hash]
        V --> E[Evaluator<br/>LLM judge or Jev]
    end
    Analysis --> Ask
    Analysis --> W[Workspace: Overview · Map · Issues · Files · Ask]
    Ask --> W
```

1. **Ingestion** asks GitHub for the commit and the whole file tree, classifies every path, and downloads only the source files it chose (`ingestion/`).
2. **Parse** reads each file into symbols, imports, calls and a full-text index: Python through its syntax tree, JS/TS through its imports and exports (`analysis/pipeline.py`).
3. **Report and graph** resolve imports into a file graph and turn the facts into roles, areas, flows and rule-based issues, each with the lines that prove it (`analysis/understanding/`).
4. **Ask** answers lookups straight from the index. For open questions it builds a capped, secret-redacted package of numbered code excerpts, and the answering model must cite them (`retrieval/`, `intelligence/ask.py`).
5. **Verification** rejects any claim whose citation doesn't exist or no longer matches the file, then an evaluator scores the rest; only claims that pass both are shown as verified (`verification/`, `intelligence/evaluators/`).

## Results

> **Pending: runs after the labelled ground truth is complete.** No numbers are shown until the human labels for Gate A and the review of the benchmark questions are finished.

**Gate A: does the evaluator agree with a human?** 50 hand-labelled claim and evidence pairs ([`evaluation/gate_a/`](evaluation/gate_a/); decision record in [docs/decisions/gate-a.md](docs/decisions/gate-a.md)).

| Evaluator | Accuracy | False "verified" rate | Cost per claim | Latency |
|---|---|---|---|---|
| LLM judge | pending | pending | pending | pending |
| Jev 1.13 | pending | pending | pending | pending |
| Jev 1.14 | pending | pending | pending | pending |

**Benchmark: does Ask beat a plain LLM?** 45 questions over 3 pinned repositories ([`evaluation/benchmark/`](evaluation/benchmark/)).

| Configuration | Fact coverage | Citation precision | Unsupported-claim rate | Cost per question |
|---|---|---|---|---|
| A0: plain LLM with the repository text | pending | pending | pending | pending |
| A: Ask retrieval, no graph | pending | pending | pending | pending |
| B: full evidence package | pending | pending | pending | pending |
| C: B plus verification | pending | pending | pending | pending |

## What failed and what I changed

- **Big repositories never got past the download.** Every GitHub repository came down as one zipball, capped at 100 MB and 5,000 files, and the cap counted everything: datasets, model weights, committed virtual environments. (EvidenceLoop's own first commit included its `.venv`, 14,169 files.) Now a preflight lists the tree first, skips those paths at any depth, and fetches only the source: a zipball when the whole repository is under 100 MB, otherwise a hardened sparse `git` checkout, otherwise one download per file. The limits count source files only. ([`31d7324`](https://github.com/kashu9313161/EvidenceLoop/commit/31d7324))
- **Issues cited lines that didn't prove them.** The swallowed-exception rule flagged `except Exception: pass` blocks that were deliberate fallbacks, where the code checked the variable straight afterwards. And an issue showed only its flagged line, which on its own proved nothing. Now deliberate fallbacks aren't flagged, short ranges are shown with three lines either side, and imports used only for type hints or only in docs and examples no longer count as dependencies. ([`a98b670`](https://github.com/kashu9313161/EvidenceLoop/commit/a98b670), [`6cc0bba`](https://github.com/kashu9313161/EvidenceLoop/commit/6cc0bba))
- **UTF-16 manifests and CRLF line endings.** `pip freeze > requirements.txt` in Windows PowerShell writes UTF-16; one of my own repositories has such a file, and read as UTF-8 it is garbage. Text is now decoded by its byte-order mark, and a UTF-16 manifest is reported as an issue, because GitHub's dependency graph and many CI steps can't read it. Git on Windows rewrites line endings to CRLF: the sparse checkout turns that off so files match the sizes the preflight checked, and `.gitattributes` keeps LF endings for the files the Docker image reads. ([`31d7324`](https://github.com/kashu9313161/EvidenceLoop/commit/31d7324), [`30cb506`](https://github.com/kashu9313161/EvidenceLoop/commit/30cb506))
- **The model can invent citations.** Ask's answering model cites numbered evidence ids, and nothing stops it citing one it was never sent. Every citation is now checked before any evaluator sees it: the id must exist, the file must be in the snapshot, the lines must be in range, and the text must still hash to what was sent. A test feeds in a claim citing `E99` and checks it is rejected without being judged. ([`cf53de2`](https://github.com/kashu9313161/EvidenceLoop/commit/cf53de2))
- **CI wasn't testing the code I was writing.** CI ran only on pushes to `main`, so the whole V2 branch went untested and a lint error sat there unnoticed. It now runs on every push and pull request, and also builds and starts the Docker image. ([`a37b635`](https://github.com/kashu9313161/EvidenceLoop/commit/a37b635))

## Quick start

**Local** (Python 3.11+, Node 20+):

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"              # or "." for no AI SDKs
cd web && npm install && npm run build && cd ..
python -m cli.main serve             # then open http://127.0.0.1:8000
```

Or from the command line: `python -m cli.main analyze pallets/itsdangerous` (add `--commit <sha>` to pin a commit).

**Docker** (Compose v2):

```bash
cp .env.example .env        # optional: add an AI key or GITHUB_TOKEN; never commit .env
docker compose up --build   # then open http://127.0.0.1:8000
```

Analyses are kept in `data/` (in Docker, the `evidenceloop-data` volume); set `EL_DATA_DIR` to move them. Use `127.0.0.1` rather than `localhost`: on Windows `localhost` tries IPv6 first and slows every request. Without a token GitHub allows 60 API requests an hour (about 30 analyses); a `GITHUB_TOKEN` raises that to 5,000. A public demo mode (`EL_DEMO=1`, with a daily AI budget and rate limits) and a Render blueprint are described in [docs/DEPLOY.md](docs/DEPLOY.md).

Checks: `ruff check .`, `pytest -q` (offline), and `npm test` and `npm run build` in `web/`.

## AI features (optional)

Everything above works without AI, lookups included. With a `GEMINI_API_KEY` (free tier) or an `ANTHROPIC_API_KEY`, EvidenceLoop also:

- explains what each file and function does, with the parts it names checked against the real code;
- answers open questions in Ask with claims that are checked, then scored by an evaluator: an LLM judge, or TypeSafe's Jev with `EL_EVALUATOR=jev`.

| Provider | Key | Default model |
|---|---|---|
| Google Gemini | `GEMINI_API_KEY` | `gemini-3.5-flash-lite` |
| Anthropic Claude | `ANTHROPIC_API_KEY` | `claude-haiku-5-5` |

One question is capped at 60,000 tokens and $0.05 at list prices (`EL_MAX_TOKENS_PER_ASK`, `EL_MAX_COST_PER_ASK`). A claim is verified when its citations check out and the evaluator scores support at least 0.80, sufficiency at least 0.70 and contradiction under 0.50 (`EL_T_SUPPORT`, `EL_T_SUFFICIENCY`, `EL_T_CONTRADICTION`); Gate A will calibrate these thresholds. `EL_PROVIDER`, `EL_MODEL_EXPLAIN`, `EL_MODEL_ASK` and `EL_MODEL_JUDGE` choose the provider and models. On Gemini's free tier, Google may use what is sent to improve its products.

## Safety and privacy

- **The repository is never run.** Code is parsed, never executed; dependencies are never installed.
- **Decide first, then fetch.** Paths are classified before any content is downloaded. ZIPs are listed before anything is extracted, with checks for path traversal, zip bombs, encryption and duplicates. The `git` checkout runs with symlinks, hooks, submodules, LFS and local transports turned off.
- **What leaves your machine is logged.** Without an AI key, nothing does. With one, only the file or the numbered excerpts being asked about are sent, with likely secrets removed. Every call is logged with its exact prompt in the `provider_sends` table, and "What was sent" shows it in the app.
- **Local by default.** The server answers only on 127.0.0.1 and refuses other host names and cross-site requests. A `GITHUB_TOKEN` is sent only to api.github.com. Removing a repository deletes its analysis, explanations and questions.

How it works in more detail: [docs/PROJECT_GUIDE.md](docs/PROJECT_GUIDE.md). What's built and what's next: [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).

## License

MIT. See [LICENSE](LICENSE).
