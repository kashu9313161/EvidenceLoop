# Deploying EvidenceLoop

For running it on your own machine, see the [README](../README.md#quick-start).

`EL_DEMO=1` makes a deployment safe to leave on a public URL, where anyone could otherwise spend
your AI key, fill the disk or delete what others are reading:

- At startup the benchmark's three pinned snapshots (itsdangerous, minbpe and fastapi; see
  [`evaluation/benchmark/README.md`](../evaluation/benchmark/README.md)) are analysed in the background if they aren't yet, so there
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
