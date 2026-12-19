"""Small data types shared by the extractor, checker, and reporters."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Status(str, Enum):
    """How one unique link target ended up."""

    OK = "ok"
    DEAD = "dead"
    REDIRECTED = "redirected"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class LinkRef:
    """One place a link was found. ``source`` is a path or a URL."""

    url: str
    source: str
    line: int = 0  # 0 when the source has no meaningful line (sitemap, CLI arg)

    @property
    def location(self) -> str:
        return f"{self.source}:{self.line}" if self.line else self.source


@dataclass
class CheckResult:
    """The verdict for one unique target, plus every place it was used."""

    url: str
    status: Status
    occurrences: list[LinkRef] = field(default_factory=list)
    http_status: int | None = None
    final_url: str | None = None
    redirect_chain: list[str] = field(default_factory=list)
    elapsed_ms: float | None = None
    reason: str = ""
    from_cache: bool = False

    @property
    def is_slow(self) -> bool:
        # Set by the engine against the caller's threshold; stored on the
        # instance so reporters do not need the config threaded through.
        return getattr(self, "_slow", False)

    @is_slow.setter
    def is_slow(self, value: bool) -> None:
        self._slow = value

    def to_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "status": self.status.value,
            "http_status": self.http_status,
            "final_url": self.final_url,
            "redirect_chain": list(self.redirect_chain),
            "elapsed_ms": round(self.elapsed_ms, 1) if self.elapsed_ms is not None else None,
            "slow": self.is_slow,
            "reason": self.reason,
            "from_cache": self.from_cache,
            "locations": [ref.location for ref in self.occurrences],
        }
