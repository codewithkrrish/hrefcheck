"""On-disk result cache so re-runs in CI do not re-hit every URL.

Only http(s) verdicts are cached (local files are cheap to re-stat, and a
file appearing/disappearing should show up immediately). A corrupt or
half-written cache file is treated as empty, never as a fatal error.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from .models import CheckResult, Status

DEFAULT_TTL_SECONDS = 24 * 60 * 60


def default_cache_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "hrefcheck" / "cache.json"


class ResultCache:
    """A tiny JSON cache keyed by URL, with a per-entry expiry."""

    def __init__(self, path: Path | None, ttl_seconds: float = DEFAULT_TTL_SECONDS) -> None:
        self.path = path
        self.ttl = ttl_seconds
        self._entries: dict[str, dict[str, object]] = {}
        if path is not None and path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._entries = {str(k): v for k, v in data.items() if isinstance(v, dict)}
            except (OSError, ValueError):
                self._entries = {}  # corrupt cache: start fresh, do not crash

    def get(self, url: str, now: float | None = None) -> CheckResult | None:
        entry = self._entries.get(url)
        if entry is None:
            return None
        checked_at = entry.get("checked_at")
        if not isinstance(checked_at, (int, float)):
            return None
        if (now if now is not None else time.time()) - checked_at > self.ttl:
            return None
        try:
            status = Status(str(entry.get("status")))
        except ValueError:
            return None
        return CheckResult(
            url=url,
            status=status,
            http_status=entry.get("http_status") if isinstance(entry.get("http_status"), int) else None,
            final_url=entry.get("final_url") if isinstance(entry.get("final_url"), str) else None,
            redirect_chain=[str(u) for u in entry.get("redirect_chain", []) if isinstance(u, str)],
            elapsed_ms=float(entry["elapsed_ms"]) if isinstance(entry.get("elapsed_ms"), (int, float)) else None,
            reason=str(entry.get("reason", "")),
            from_cache=True,
        )

    def put(self, result: CheckResult, now: float | None = None) -> None:
        if self.path is None:
            return
        self._entries[result.url] = {
            "status": result.status.value,
            "http_status": result.http_status,
            "final_url": result.final_url,
            "redirect_chain": list(result.redirect_chain),
            "elapsed_ms": result.elapsed_ms,
            "reason": result.reason,
            "checked_at": now if now is not None else time.time(),
        }

    def save(self) -> None:
        """Write the cache atomically (temp file + rename)."""
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._entries, handle, indent=1, sort_keys=True)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
