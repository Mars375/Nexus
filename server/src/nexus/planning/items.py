"""One Planning item and the cut of a list (plan A2a P3, P6).

The same fixed shape for every section: `kind`, `at`, `day` (its Paris day, cut by the server),
`ref`, `title`, `status`, `agent`. Nothing else: no objective, next action, body or options.
"""

from __future__ import annotations

from datetime import datetime

from nexus.planning.window import paris_day, utc

LIMIT = 500  # per list; read at each call (the tests lower it)
_KINDS = {"due": 0, "follow_up": 1, "ask_due": 2}


def entry(kind: str, at: datetime, ref: str, title: str, status: str,
          agent: str | None) -> dict:
    return {"kind": kind, "at": at.isoformat(), "day": paris_day(at), "ref": ref,
            "title": title, "status": status, "agent": agent}


def order_key(pair: tuple[datetime, int, dict]) -> tuple:
    """Instants in UTC (never text), then the kind, then the number."""
    at, number, item = pair
    return (utc(at), _KINDS[item["kind"]], number)


def cut(pairs: list[tuple[datetime, int, dict]], name: str = "items") -> dict:
    """Sorted, cut at `LIMIT`; the total counts before the cut. `items` gives `items`, `total`,
    `truncated`; another list name gives `<name>`, `<name>_total`, `<name>_truncated`."""
    pairs.sort(key=order_key)
    limit = LIMIT
    total, truncated = ("total", "truncated") if name == "items" else (
        f"{name}_total", f"{name}_truncated")
    return {name: [p[2] for p in pairs[:limit]], total: len(pairs),
            truncated: len(pairs) > limit}
