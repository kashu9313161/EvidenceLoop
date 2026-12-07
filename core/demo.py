"""Public demo mode (EL_DEMO=1): a deployment anyone can reach must not spend the owner's AI key
without limit, fill the disk, or let one visitor delete what others are reading.

- Three pinned repositories are analysed at startup, so there is something to browse at once.
- New analyses: at most DEMO_MAX_SOURCE_FILES source files, DEMO_ANALYSES_PER_HOUR per IP an
  hour, no "*" scope (most important files of a bigger repository) and no uploads.
- Ask and AI explanations share one daily budget (EL_DEMO_DAILY_USD, default $1.00). Once it is
  spent, AI is off until midnight UTC (`intelligence.providers.chosen_provider` says why).
- Remove and sign-in are off.

Everything here is read per call, so tests can switch demo mode on and off with the environment.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta

BANNER = "Public demo: AI answers share a small daily budget. Run it locally for full use."

# (owner, name, commit): the benchmark's pinned snapshots (evaluation/benchmark/README.md).
SEEDS = [
    ("pallets", "itsdangerous", "672971d66a2ef9f85151e53283113f33d642dabd"),
    ("karpathy", "minbpe", "1acefe89412b20245db5a22d2a02001e547dc602"),
    ("fastapi", "fastapi", "05e6df7e906c3decba377c37548019973f40bf15"),
]

DEMO_MAX_SOURCE_FILES = 500
DEMO_ANALYSES_PER_HOUR = 3
DEFAULT_DAILY_USD = 1.00

REMOVE_OFF = "Removing repositories is turned off in the public demo."
UPLOADS_OFF = ("Uploads are turned off in the public demo. Analyse a public GitHub repository, "
               "or run EvidenceLoop locally to upload a ZIP or a folder.")
SCOPE_ALL_OFF = (f"The public demo analyses at most {DEMO_MAX_SOURCE_FILES} source files. Pick a "
                 "folder, or run EvidenceLoop locally to analyse the whole repository.")


def demo_enabled() -> bool:
    return os.environ.get("EL_DEMO", "").strip().lower() in {"1", "true", "yes", "on"}


def daily_limit_usd() -> float:
    try:
        value = float(os.environ.get("EL_DEMO_DAILY_USD", "").strip() or DEFAULT_DAILY_USD)
    except ValueError:
        return DEFAULT_DAILY_USD
    return max(0.0, value)


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def next_reset() -> datetime:
    """The next midnight UTC, when the daily budget starts again."""
    now = datetime.now(UTC)
    return datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)


def budget_spent_message() -> str:
    return ("The public demo's AI budget for today is spent, so AI answers and explanations are "
            f"off until midnight UTC ({next_reset():%Y-%m-%d %H:%M} UTC). Lookups, the map and "
            "the code facts still work. Run EvidenceLoop locally with your own key for full use.")


class DailyLedger:
    """What AI has cost today, shared by every request. It starts from the day's
    `provider_sends` (so a restart doesn't hand out the budget again) and then counts in memory,
    because a question's sends are written only when it finishes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._day: str | None = None
        self._spent = 0.0

    def _roll(self) -> None:
        today = _today()
        if self._day != today:
            self._day = today
            self._spent = _logged_cost(today)

    def spent(self) -> float:
        with self._lock:
            self._roll()
            return self._spent

    def remaining(self) -> float:
        return max(0.0, daily_limit_usd() - self.spent())

    def exhausted(self) -> bool:
        return self.remaining() <= 0.0

    def fits(self, estimate: float) -> bool:
        """Whether a call costing up to `estimate` fits in what is left today."""
        with self._lock:
            self._roll()
            return self._spent + estimate <= daily_limit_usd()

    def add(self, cost: float) -> None:
        with self._lock:
            self._roll()
            self._spent += cost

    def reset(self) -> None:
        """Forget the in-memory count (tests)."""
        with self._lock:
            self._day = None
            self._spent = 0.0


def _logged_cost(day: str) -> float:
    from storage.database import get_connection, initialize_database

    try:
        initialize_database()
        with get_connection() as connection:
            row = connection.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) AS spent FROM provider_sends "
                "WHERE substr(sent_at, 1, 10) = ?", (day,)).fetchone()
    except Exception:  # a broken database must not hand out a fresh budget either
        return daily_limit_usd()
    return float(row["spent"] or 0.0)


ledger = DailyLedger()


class RateLimiter:
    """At most `limit` events per key in a sliding `window` of seconds."""

    def __init__(self, limit: int, window: float = 3600.0) -> None:
        self.limit = limit
        self.window = window
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = {}

    def allow(self, key: str, now: float | None = None) -> float | None:
        """Record an event and return None, or return how many seconds until one is allowed."""
        now = time.time() if now is None else now
        with self._lock:
            for stale in [k for k, q in self._events.items() if q and now - q[-1] >= self.window]:
                del self._events[stale]  # keep memory bounded by recent visitors
            events = self._events.setdefault(key, deque())
            while events and now - events[0] >= self.window:
                events.popleft()
            if len(events) >= self.limit:
                return self.window - (now - events[0])
            events.append(now)
            return None

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


analyses = RateLimiter(DEMO_ANALYSES_PER_HOUR)


def client_ip(peer: str | None, forwarded_for: str | None, headers=None) -> str:
    """The visitor's address. EL_CLIENT_IP_HEADER names a header a trusted proxy sets to it
    (such as `true-client-ip`). Otherwise, behind a proxy, EL_TRUSTED_PROXY_HOPS says how many
    proxies append to X-Forwarded-For; the address is read that many entries from the right,
    because anything to the left of what our proxies added is whatever the client sent."""
    header = os.environ.get("EL_CLIENT_IP_HEADER", "").strip().lower()
    if header and headers is not None:
        value = (headers.get(header) or "").strip()
        if value:
            return value
    raw = os.environ.get("EL_TRUSTED_PROXY_HOPS", "").strip()
    hops = int(raw) if raw.isdigit() else 0
    if hops and forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if len(parts) >= hops:
            return parts[-hops]
    return peer or "unknown"


# Seeding: which pinned repositories are ready, for /api/health.
seed_status: dict[str, str] = {}


def seed_snapshot_id(owner: str, name: str, commit: str) -> str:
    return f"github:{owner}/{name}@{commit}"


def seed(ingest=None, analyse=None) -> None:
    """Analyse each pinned repository that isn't analysed yet, one after another. Already
    analysed ones (a persistent disk) cost nothing. `ingest` and `analyse` are for tests."""
    from analysis.understanding.report import load_report, run_full_analysis
    from ingestion.service import ingest_github_repository
    from storage.database import get_snapshot

    ingest = ingest or ingest_github_repository
    analyse = analyse or run_full_analysis
    for owner, name, commit in SEEDS:
        snapshot_id = seed_snapshot_id(owner, name, commit)
        seed_status[snapshot_id] = "pending"
    for owner, name, commit in SEEDS:
        snapshot_id = seed_snapshot_id(owner, name, commit)
        try:
            if get_snapshot(snapshot_id) is None:
                seed_status[snapshot_id] = "fetching"
                ingest(f"https://github.com/{owner}/{name}", commit=commit)
            if load_report(snapshot_id) is None:
                seed_status[snapshot_id] = "analysing"
                analyse(snapshot_id)
            seed_status[snapshot_id] = "ready"
        except Exception as exc:  # one failure (GitHub's rate limit) must not stop the others
            seed_status[snapshot_id] = f"error: {type(exc).__name__}: {exc}"


def start_seeding() -> threading.Thread:
    thread = threading.Thread(target=seed, name="demo-seed", daemon=True)
    thread.start()
    return thread


def state() -> dict:
    """The demo part of /api/health."""
    if not demo_enabled():
        return {"enabled": False}
    spent = ledger.spent()
    limit = daily_limit_usd()
    return {
        "enabled": True,
        "banner": BANNER,
        "daily_budget_usd": limit,
        "spent_today_usd": round(spent, 6),
        "budget_left_usd": round(max(0.0, limit - spent), 6),
        "ai_paused": spent >= limit,
        "resets_at": next_reset().isoformat().replace("+00:00", "Z"),
        "limits": {"max_source_files": DEMO_MAX_SOURCE_FILES,
                   "analyses_per_hour_per_ip": DEMO_ANALYSES_PER_HOUR,
                   "scope_all": False, "uploads": False, "remove": False, "sign_in": False},
        "seeds": dict(seed_status),
    }
