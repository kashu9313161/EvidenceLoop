"""Write the Home page's sample map (web/src/assets/sample-graph.json) from a stored report.

    python -m scripts.export_sample_graph                         # pallets/itsdangerous
    python -m scripts.export_sample_graph "github:owner/repo@sha"

The repository must have been analysed first (`python -m cli.main analyze pallets/itsdangerous`).
Only what the preview draws is kept: file paths, areas, fan-in, and the import and test links.
The web app bundles the file, so the preview works on a fresh install with no API call.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from analysis.understanding.report import load_report, run_full_analysis
from storage.database import list_snapshots

OUT = Path(__file__).resolve().parents[1] / "web" / "src" / "assets" / "sample-graph.json"
DEFAULT_REPOSITORY = "github:pallets/itsdangerous"


def sample(report: dict, repository: str) -> dict:
    nodes = [n for n in report["graph"]["nodes"] if n["status"] != "failed"]
    keep = {n["id"] for n in nodes}
    edges = [e for e in report["graph"]["edges"] if e["source"] in keep and e["target"] in keep]
    used = {n["area"] for n in nodes}
    return {
        "repository": repository,
        "snapshot_id": report["snapshot"]["id"],
        "areas": [a["name"] for a in report["architecture"]["areas"] if a["name"] in used],
        "nodes": [{"id": n["id"], "name": n["name"], "area": n["area"], "fan_in": n["fan_in"],
                   "is_entry": n["is_entry"], "is_test": n["is_test"]}
                  for n in sorted(nodes, key=lambda n: n["id"])],
        "edges": [{"source": e["source"], "target": e["target"], "tier": e["tier"],
                   "kind": e["kind"]}
                  for e in sorted(edges, key=lambda e: (e["source"], e["target"]))],
    }


def main(argv: list[str]) -> int:
    snapshot_id = argv[0] if argv else next(
        (row["snapshot_id"] for row in list_snapshots()
         if row["snapshot_id"].startswith(DEFAULT_REPOSITORY + "@")), None)
    if snapshot_id is None:
        print("pallets/itsdangerous isn't analysed yet. Run: "
              "python -m cli.main analyze pallets/itsdangerous", file=sys.stderr)
        return 1
    report = load_report(snapshot_id) or run_full_analysis(snapshot_id)
    repository = snapshot_id.split("@", 1)[0].removeprefix("github:")
    data = sample(report, repository)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {OUT} ({len(data['nodes'])} files, {len(data['edges'])} links)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
