# Benchmark: do Ask's retrieval and verification beat a plain LLM?

There are 45 questions about three pinned repositories, and each is answered four ways. Every
answer is scored the same way, on five things:

- graded facts
- checked citations
- an after-the-fact verification of every claim
- latency
- cost

| Repository | Snapshot |
|---|---|
| pallets/itsdangerous | `github:pallets/itsdangerous@672971d66a2ef9f85151e53283113f33d642dabd` |
| karpathy/minbpe | `github:karpathy/minbpe@1acefe89412b20245db5a22d2a02001e547dc602` |
| fastapi/fastapi | `github:fastapi/fastapi@05e6df7e906c3decba377c37548019973f40bf15` |

Each repository has 15 questions: 5 lookups, 6 how-it-works and 4 change-impact.

## The four configurations

| | What the answering model gets | Claims checked? |
|---|---|---|
| **A0** plain LLM | The repository's source, with no retrieval. Production files come first, most important first, then tests. Lines are numbered and the source is cut to the per-question limits (`EL_MAX_TOKENS_PER_ASK`, `EL_MAX_COST_PER_ASK`). It answers in the same structured claims as Ask, citing `path` + line range. | No |
| **A** full-text evidence | Ask's code evidence only, without graph neighbours or related issues. | No |
| **B** Ask's evidence | Ask's full evidence package: code items, graph neighbours (imports, callers) and related issues. | No |
| **C** Ask as it ships | B, then the citation checks and the evaluator (`EL_EVALUATOR`). Only verified claims count as stated; insufficient and rejected claims are reported separately. | Yes |

Each pair of neighbouring configurations isolates one thing:

- **A0 vs A: retrieval.** Is picking the evidence better than handing the model the whole
  repository?
- **A vs B: graph context.** Do imports, callers and issues help? A's code items are exactly B's,
  so this is the only difference.
- **B vs C: verification.** What does checking claims take out, and what does it cost?

Under A, B and C, lookups ("where is X defined", "what calls X") go through the router, as they
do in the app. The results show how many were answered from the index with no AI call. A0 has no
router, so the model answers lookups too.

The configurations are `AskOptions` presets in `intelligence/ask.py` (`CONFIGURATIONS`). They are
not exposed in the UI, and benchmark runs aren't stored as asks. Every provider call is still
logged in `provider_sends`.

## Files

- `questions.yaml`: the questions. Each has an `id`, `snapshot`, `kind`, `question`,
  `expected_facts` (2–4), `expected_paths` (path, line range, optional `contains`) and `reviewed`.
- `verify.py`: checks the schema, re-reads every expected range from the snapshot on disk and
  reports review progress.
- `label_sheet.py`: writes `LABEL_SHEET.md`, which shows each question with its facts and the
  numbered expected code, for review.
- `review.py`: reviews the questions one screen at a time in a terminal, with the expected code
  highlighted. Enter marks a question `reviewed: true`, `e` opens it in your editor, `s` skips,
  `b` goes back and `q` quits. It saves after every question.
- `run.py`: runs the configurations and writes the results.
- `metrics.py`: the metrics, the fact grader, the after-the-fact checks and the grader-check export.
- `results/`: one set of files per run id:
  - `<run_id>.json`: everything, including every claim, citation, grading with its reasoning, and
    send.
  - `<run_id>.results.md`: the tables.
  - `<run_id>.grader_check.md`: gradings to check by hand.

## Adding a question

1. Use a snapshot that is in your database (its id looks like `github:owner/name@sha`). To add a
   repository, load it at a fixed commit as in [Loading the snapshots](#loading-the-snapshots).
2. Add an entry to `questions.yaml` with `reviewed: false`.
   - **Facts:** make each one short, specific and independent of the others, because the grader
     judges each fact on its own.
   - **Expected paths:** say where the answer lives. `start` and `end` are 1-based and inclusive. A
     cited range counts if it overlaps one of these. Add `contains` (text that must appear in the
     range) so verify catches a range that has drifted.
   - **Lookups:** phrase them the way the router expects, for example `where is X defined` or
     `what calls X`, with no question mark. Their facts should name only locations and callers:
     an answer read from the index states nothing else.
3. Run `python -m evaluation.benchmark.verify` and fix anything it reports.
4. Run `python -m evaluation.benchmark.review` and press Enter on the question. Or run
   `python -m evaluation.benchmark.label_sheet`, read it in `LABEL_SHEET.md`, then set
   `reviewed: true` by hand.

Keep the mix (5 / 6 / 4 per repository) unless you mean to change it: the per-kind results are
read against it.

## Running

You need two things:

- The snapshots in your local database (see [Loading the snapshots](#loading-the-snapshots)).
- An answering model: `GEMINI_API_KEY` or `ANTHROPIC_API_KEY`, with `EL_PROVIDER` to choose when
  both are set.

### Loading the snapshots

`analyze` with a snapshot id that isn't stored yet ingests that exact commit, then analyses it:

```powershell
python -m cli.main analyze "github:pallets/itsdangerous@672971d66a2ef9f85151e53283113f33d642dabd"
```

```powershell
python -m cli.main analyze "github:karpathy/minbpe@1acefe89412b20245db5a22d2a02001e547dc602"
```

```powershell
python -m cli.main analyze "github:fastapi/fastapi@05e6df7e906c3decba377c37548019973f40bf15"
```

`analyze owner/repo --commit <sha>` and a `https://github.com/owner/repo/commit/<sha>` URL (in
the CLI or the web app) do the same thing. Either way the snapshot id is `github:owner/name@<sha>`,
the one `questions.yaml` names.

- The commit must be the full 40-character SHA, and GitHub must confirm it is in the history of
  the repository's default branch. All three are.
- Don't pass `--scope`. A scoped snapshot gets a different id (`...#folder`) that the questions
  don't name. All three fit the default source limits (fastapi has about 3,000 source files).
- Each repository needs only a handful of GitHub API calls, well within the anonymous limit of
  60 an hour. Set `GITHUB_TOKEN` if you hit it.

Then run `python -m evaluation.benchmark.verify`: it reports any snapshot that is still missing.

`run.py` won't start unless every question is reviewed. Use `--allow-unreviewed` for trial runs
only.

Check the questions:

```powershell
python -m evaluation.benchmark.verify
```

Print the estimate. Nothing is sent:

```powershell
python -m evaluation.benchmark.run --estimate
```

A small trial with a hard spend cap:

```powershell
python -m evaluation.benchmark.run --repo minbpe --limit 3 --max-usd 0.10 --run-id trial --allow-unreviewed
```

The full run:

```powershell
python -m evaluation.benchmark.run --max-usd 3 --run-id full-1
```

Two runs side by side:

```powershell
python -m evaluation.benchmark.run --compare full-1 full-2
```

| Flag | What it does |
|---|---|
| `--configs A0,A,B,C` | Which configurations to run (default: all). |
| `--repo TEXT` | Only questions whose snapshot id contains TEXT, for example `minbpe`. |
| `--limit N` | Only the first N questions. |
| `--max-usd X` | The most this invocation may spend: answering, judging, grading and after-the-fact checks together. Before each call is sent, it is checked as if it used its whole output allowance, so the cap is never passed. The pair that would pass it is dropped and the run stops cleanly, keeping what it has. |
| `--run-id ID` | Results go to `results/<ID>.json`. Running again with the same id resumes: finished pairs are skipped, failed ones are tried again, and the models must match. |
| `--yes` | Don't wait for confirmation after the estimate. |
| `--estimate` | Print the estimate and exit. |
| `--allow-unreviewed` | Run questions that aren't reviewed yet. |
| `--compare A B` | Print two runs' metrics per configuration, with the difference. |

Before anything is sent, the run prints the model calls and the cost it expects per
configuration, then waits for a yes. The estimate is worked out offline: it builds the router
results, the evidence and A0's source exactly as the run will, and assumes a typical answer
length. The "high" column assumes every output allowance is used. At the list prices in
`intelligence/budget.py`, a full run of 180 pairs comes to roughly:

- Haiku answering, Gemini Flash-Lite grading: $0.50
- Gemini only: $1.50
- Claude only (Haiku answering, Sonnet grading): $1.50

Run `--estimate` for current figures.

Each question runs every configuration in turn, so a run that stops early still compares the
configurations on the same questions.

**Models.** The answering and judging models come from the environment, as in the app:

- `EL_PROVIDER` and `EL_MODEL_ASK` choose the answering model.
- `EL_EVALUATOR` and `EL_MODEL_JUDGE` choose the evaluator and its model.

The grader is chosen by `metrics.choose_grader`, in this order:

1. The other provider, if its key is set.
2. A larger model from the same provider (Haiku is graded by Sonnet, Gemini Flash-Lite by Gemini
   Flash).
3. The answering model itself, which `results.md` flags.

`EL_GRADE_PROVIDER` and `EL_MODEL_GRADE` override this choice.

**Snapshots.** The commits are pinned. Load them on a fresh machine (see
[Loading the snapshots](#loading-the-snapshots)) and you get exactly these snapshots, whatever
the branches point at today.

## Reading results.md

The header gives the date and code version, the answering model, the evaluator, the grader (and
why it was chosen), the snapshot ids, the per-question limits and the thresholds. A run that
stopped early is marked **Incomplete**, with the reason. Then there is one table per
configuration, the same table for each kind, the cost, and a pointer to the grader check.

| Column | Meaning |
|---|---|
| Questions | Pairs recorded for that configuration. |
| Fact coverage | The share of a question's expected facts present in its stated claims, averaged over questions. Judged by the grader (see the caveat below). |
| Citation precision | The share of cited ranges that overlap an expected range (same file, shared lines). Questions with no citation are left out. |
| Citation recall | The share of expected ranges that some cited range overlaps. |
| Unsupported claims | The share of stated claims that fail the citation checks or the evaluator when both are run after the fact. Every configuration is checked with the same checks and evaluator as C. C states only claims that passed them, so its rate is zero by construction. Read it next to A's and B's rate, which is what verification would have removed, and next to C's raw rate. |
| Raw unsupported | The same check over every claim the model made, before C filters any out. |
| Latency p50 / p95 | The sum of the configuration's provider round trips for one question: zero for a lookup answered from the index. It doesn't include retrieval time; `wall_ms` in the JSON does. |
| Tokens / question, Cost / question | The configuration's own calls only (answering, and C's judging). Grading and the after-the-fact checks are measurement, reported under Cost. "-" means a model's price isn't known. |
| Lookup accuracy | The share of lookups that cite every expected range. |
| Lookups with zero AI | The share of lookups answered with no provider call. |
| Claims stated | Unverified claims (A0, A, B) or verified claims (C, and lookups from the index). |
| Insufficient / rejected | Claims not stated because verification didn't pass them. |

Compare configurations within one run, not across runs: inside a run they share the questions,
models and grader. Use `--compare` to see how a change moves each metric between runs. With 15
questions per kind, one question is about 7 points, so read small gaps as noise.

## The grader caveat

Fact coverage is judged by a language model, so treat it as a measurement with error, not ground
truth. The grader works like this:

- It is a different model from the answering one wherever possible.
- It uses a fixed rubric (`metrics.GRADER_SYSTEM`).
- It sees only the stated claims, never the summary, so every configuration is graded on the same
  footing.
- It gives one verdict and one reason per fact.

It can still be too lenient with a paraphrase or too strict with a fact that is only partly
stated. It may also favour answers written in its own style, which is why it shouldn't be the
answering model.

- Every grading is kept in the run's JSON, with the grader's reasoning for each fact.
- `<run_id>.grader_check.md` holds 10 gradings picked at random, seeded by the run id. Mark each
  fact. If you agree with the grader on fewer than about 90% of facts, don't trust fact coverage:
  fix the rubric or the facts, then grade again under a new run id.
- Citation precision and recall don't depend on the grader. The unsupported-claim rate depends on
  the evaluator, not the grader.
