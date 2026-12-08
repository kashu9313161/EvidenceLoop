# EvidenceLoop V2: plan

**Version 2.1, December 8, 2026.** First written November 18 as V2.0; replaces the V1 plan (v1.1). Section 3 is
what is built, section 4 what is left. For how the product works today, see [PROJECT_GUIDE.md](PROJECT_GUIDE.md).

## 1. Why V1 was replaced

V1 had a solid core (safe ingestion, a real Python parser) but the product on top of it failed the only test that
matters: a new user could not tell what to do or what they had learned.

| V1 problem | Cause | V2 answer |
|---|---|---|
| Eight sidebar pages, six of them "coming soon" | The UI mirrored the build plan, not the user's task | One input, then one workspace per repository with four views |
| Analysis showed raw class and function tables | Parsing was treated as the product instead of the input | An understanding layer turns facts into a summary, a map, flows and issues |
| No way to see how files connect | The graph was scheduled for a later milestone | The graph is built in the same pass and is the centre of the product |
| Streamlit could not do a smooth, clickable graph | Every click reruns the whole page | React + FastAPI; the engine and storage are unchanged Python |
| Nothing was flagged as wrong | Issues depended on an LLM milestone | Deterministic rules find real problems now, with exact lines as evidence |

## 2. Product principles (unchanged in spirit, now enforced in the UI)

1. **One flow.** Paste a repository → watch it being read → land in its workspace. Nothing else to learn.
2. **Explain before listing.** Every screen opens with a sentence a person would say, then the details.
3. **Every claim is checkable.** Issues and descriptions point to files and lines at a pinned commit.
4. **Honest coverage.** The workspace says what was read, what was skipped and why, and which links are guesses.
5. **Never run the repository's code.**
6. **No placeholder screens.** A feature appears when it works.

## 3. What is built

### The workspace (V2.0, November 18)

### Experience

| Screen | What it does |
|---|---|
| Home | One field for a GitHub URL (or drop a ZIP). Live, step-by-step progress. List of analysed repositories with a one-line summary each. |
| Overview | A plain-English headline, the README's own description, key facts, how the code is organised (areas), where it starts (entry-point flows), HTTP routes, the issues to fix first, the files that matter most, the stack, and what was analysed. |
| Map | Obsidian-style dependency graph. Size = how many files depend on it; colour = area or issue severity; red ring = import cycle; dashed = best-guess link. Hover traces a file's connections; click opens its details; "Show what depends on it" lights up everything a change would reach. Files or areas view, search, test and orphan toggles. |
| Issues | Ranked by how far each problem spreads. Each one says why it matters, what to do, how sure we are, and shows the exact code. Filter by severity and kind. |
| Files | Folder tree with issue markers, the file's role and description, its classes and functions with complexity, the code with syntax highlighting, and what uses it. |
| Search | Ctrl/⌘ K across file names, classes and functions, and full text. |
| Details panel | Opens from anywhere: what the file is for, its numbers, its issues, what uses it, what it uses, its tests, its most complex functions. |

Light and dark themes, keyboard focus, reduced motion and phone widths are supported.

### Understanding engine (`analysis/`)

| Part | Detail |
|---|---|
| Import resolution | Python: relative imports, `src/` layouts, monorepo project roots, submodule imports. JS/TS: relative paths, index files, `@/` aliases, asset imports ignored. Each link is **confirmed** (only one file fits) or **inferred** (ambiguous, or shadows a standard-library name). |
| Graph metrics | Fan-in (distinct importing files, tests excluded), impact (everything that reaches a file), PageRank importance, import cycles, test links. |
| File roles | Entry point, API, UI, script, core, model, config, package, test, build script, stub, component, with the reason. |
| Descriptions | Deterministic sentences: module docstring, what it defines, routes, who uses it, what it builds on, tests, libraries. |
| Areas and flows | Folder areas (monorepos descend automatically), cross-area dependencies, entry-point flows three levels deep, HTTP routes. |
| Stack | Frameworks and libraries from imports and hand-written manifests; Docker and CI from files. Frozen `pip freeze` lists are not mistaken for the stack. |
| Issue rules (12) | Import cycles; complex/long/deeply nested functions; large modules; god classes; mutable default arguments; swallowed and bare exceptions; wildcard imports; possible hard-coded credentials (redacted); untested hubs; no tests; unpinned and undeclared dependencies (type-checking-only imports excluded); UTF-16 manifests; unconnected modules; no CI. |
| Coverage | Files discovered, parsed, indexed, skipped (with reasons) and failed; import resolution rate; confirmed vs inferred links. |

Verified on itsdangerous, markupsafe, ML-Projects and on EvidenceLoop itself, where it found two real undeclared
dependencies and flagged the report builder as too complex (since refactored).

### Interfaces and quality

- `api/main.py`: analysis jobs with live progress, report, file view, search; serves the built web app.
- `cli/main.py`: `serve`, `analyze` (with `--commit` and `--scope`), `report`, `list`, `coverage`.
- 515 Python tests, all offline, plus the web app's node tests; `ruff` clean. CI runs them on every push and
  pull request (Ubuntu and Windows, Python 3.11 and 3.12), builds the web app, and builds and starts the Docker
  image. Moved project folders keep working (snapshot paths are re-resolved).

### Added since (November 18 to December 7)

| Area | What it does |
|---|---|
| Big repositories | A GitHub preflight lists the tree and classifies every path before anything is downloaded; only source is fetched (zipball under 100 MB, else a hardened sparse git checkout, else per-file downloads). Limits count source files only (5,000 files, 250 MB by default; ceilings 20,000 and 500 MB). Over them the person picks a folder or the most important files, and coverage says "analysed N of M source files". Big snapshots are parsed in a process pool. ZIP and folder uploads go through the same rules. |
| Pinned commits | `analyze owner/repo --commit <sha>`, `/commit/<sha>` URLs and SHA permalinks analyse that exact commit, after GitHub confirms it is in the default branch's history. |
| Function cards | A Python call graph resolved through imports, and a card per function answering five questions (what it is for, what goes in, what happens, what comes out, why) from the code, the call graph and call sites. With an AI key the answers are written by the model, checked and cached. File explanations use the same five questions. |
| Ask | One box (Ctrl K) and a chat panel. Lookups are answered from the index with no AI. Open questions get claims citing numbered evidence; each citation is checked (id, path, line range, text hash), then an evaluator (LLM judge, or Jev with `EL_EVALUATOR=jev`) scores it: verified, not enough evidence, or rejected. Per-question token and cost caps; every provider call logged with its prompt; past questions kept per repository; "Show in map" lights the cited files. |
| AI providers | Anthropic and Google Gemini behind one interface, chosen by key or `EL_PROVIDER`, with per-job models. |
| Gate A tooling | 50 drafted cases in `evaluation/gate_a/candidates.yaml`, verify and label-sheet tools, and a runner scoring the LLM judge, Jev 1.13 and Jev 1.14. See [decisions/gate-a.md](decisions/gate-a.md). |
| Benchmark harness | 45 questions over 3 pinned repositories (itsdangerous, minbpe, fastapi). Configurations A0 (plain LLM), A (no graph), B (full evidence) and C (B plus verification); metrics for fact coverage graded by a second model, citation precision and recall, unsupported claims, latency, tokens and cost, and the zero-AI share of lookups. Spend cap, resume, cost estimate before anything is sent, and `--compare` between runs. See `evaluation/benchmark/README.md`. |
| Docker and deploy | A multi-stage image (web build, then Python), `docker-compose.yml`, `/api/health`, and a Render blueprint. `EL_DEMO=1` makes a public demo safe: seeded snapshots, per-address limits, a daily AI budget, and Remove and sign-in turned off. See [DEPLOY.md](DEPLOY.md). |
| Accounts | Optional sign-in (`AUTH_ENABLED`) with GitHub tokens encrypted at rest; a repositories menu and page. |

## 4. What comes next

Ordered by what a user gains, each shippable on its own. Dates assume 15–20 hours a week.

### M3. Ask: questions answered with evidence (Nov 19 – Dec 2)

The original EvidenceLoop idea, now on solid ground: the graph and index already exist.

1. **Gate A first (Nov 19–24).** Thin `Evaluator` interface (`judge(claim, evidence) -> support, contradiction,
   sufficiency`) with Jev and an LLM-judge implementation. 40 hand-labelled cases from the three repositories
   (20 supporting, 10 not, 5 related-but-not-supporting, 5 ambiguous). Measure accuracy, calibration, cost, latency
   on Jev 1.13 and 1.14. Write `docs/decisions/gate-a.md`. Needs: TypeSafe docs and key.
2. **Retrieval.** Router (lookups answered from the index with no LLM), evidence package from full-text hits plus
   graph neighbours plus issues, capped and secret-redacted.
3. **Answering.** Claude by default behind a provider interface; structured claims that cite evidence IDs.
4. **Verification.** Deterministic checks (cited ID exists, path in snapshot, lines in range, text hash matches),
   then the evaluator. Status: verified, insufficient evidence, or rejected. A send log of what left the machine.
5. **UI.** An "Ask" box in the top bar and a side panel with claim cards; "Show in map" highlights cited files.

Done when a lookup answers with no LLM call, an analytical question returns verified claims with correct
citations, and a fabricated citation is rejected.

**Status (Dec 8): steps 2–5 built; Gate A built and tested offline, not yet run.** `JevEvaluator` (typesafe-sdk,
pinned version, small state, Retry-After retries) sits behind the same `Evaluator` protocol as the LLM judge,
selectable with `EL_EVALUATOR=jev`. `evaluation/gate_a/run.py` scores the LLM judge, Jev 1.13 and Jev 1.14.
Waiting on: human labels for the 50 cases and a TypeSafe key. Thresholds stay uncalibrated until then. Still to do
after Gate A: move the thresholds to the calibrated values, and tune evidence ranking against the benchmark.

### M4. Deeper facts

**Status (Dec 8): the function call graph is built (Python), shown on function cards; the rest is open.** Big
repositories are handled at ingestion (preflight and scope) rather than by aggregating the map.

- ~~Function-level call graph~~ (built for Python). Still to do: Impact per function, and calls in JS/TS.
- Real JS/TS parsing (tree-sitter) instead of regular expressions.
- Scanners behind one adapter: Bandit, OSV (dependency vulnerabilities, names and versions only), Gitleaks if
  installed. Each reported as "not run" when unavailable.
- Change hotspots from commit history via the GitHub API (needs a token; "not run" otherwise).
- Large repositories: folder aggregation with expand-in-place above ~400 files or ~1,500 links.

### M5. AI explanations on top of the facts

**Status (Dec 8): file and function explanations are built** (five questions each, key parts checked against the
code, cached by content, prompt version and model), on the provider layer Ask uses. Still to do:

- LLM-written summaries for areas, key files and flows, generated from the deterministic facts, cached per commit,
  and shown with the facts they rest on. Clearly labelled as generated.
- "Explain this flow" and "Explain this issue in this codebase" buttons.

### M6. Obsidian vault export (not started)

- One exporter over the same report: a note per code file with wikilinks matching the map's links, area notes,
  issue notes, a coverage note, `graph.json` colour groups matching the app's area colours.
- Parity test: exported node and link IDs equal the app's.

### M7. Review: recommendations that hold up (not started)

- LLM-proposed findings seeded by the deterministic issues and graph signals, each verified like Ask claims.
- Suggested change, alternative, regression risk and tests to write; unverified findings shown as "possible".

### M8. Benchmark

**Status (Dec 8): the harness is built, narrowed to Ask.** Three pinned repositories with 15 questions each
(5 lookups, 6 how-it-works, 4 change-impact), configurations A0, A, B and C, and the metrics in section 3. Not yet
run: the questions are drafted but not all reviewed, and runs against real models wait for that. Results go in the
README, whatever they are.

- Still to do: review the 45 questions, run all four configurations, publish the results.
- Dropped for now: two more repositories, configuration D, and review precision (it depends on M7).

### M9. Package and show

**Status (Dec 8): the Docker image, Compose file, demo mode and Render blueprint are built.** CI builds and starts
the image.

- Still to do: deploy the public demo, a static gallery (the workspace for 3–5 public repositories as a site anyone
  can browse without installing), and a demo video.

### What's left, in order

1. Label the 50 Gate A cases, run Gate A, and set the default evaluator and thresholds from it.
2. Review the 45 benchmark questions, run A0, A, B and C, and put the results in the README.
3. Deploy the public demo.
4. M4's remaining facts (JS/TS parsing, scanners, hotspots), M5's summaries, then M6, M7 and the gallery.

## 5. Kill and narrow criteria

- If review top-10 precision is below 50% on two repositories, ship V2 as an understanding tool (Overview, Map,
  Issues, Files, Ask) and drop Review.
- If the plain-LLM baseline matches Ask on correctness and citations, lead with what it can't do: the map, impact,
  coverage and deterministic issues.
- If Jev doesn't beat the LLM judge in Gate A, keep it as an optional evaluator and report the result.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Dynamic Python makes links wrong | Confirmed vs inferred tiers shown in the map; unresolved imports counted in coverage |
| Rule-based issues feel generic | Ranked by reach in the graph; every issue cites its lines; rules tuned on real repositories |
| Large repositories make an unreadable map | Areas view by default above the limits; search, focus and impact highlight |
| LLM cost and latency | Lookups skip the LLM; capped evidence; per-run budget; cheaper model for Ask |
| Prompt injection from repository text | Repository text is data inside delimiters; the LLM has no tools; injection fixture tests |
| GitHub rate limits | Optional token; history features report "not run" |

## 7. Inputs needed

- A TypeSafe Jev API key for the Gate A Jev runs.
- A Gemini or Anthropic API key for Gate A's LLM judge and the benchmark runs (tests stay offline).
- Optional GitHub token for higher rate limits and history hotspots.
