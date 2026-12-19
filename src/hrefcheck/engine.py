"""Orchestration: dedupe occurrences, check concurrently, sort for reporting."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from .cache import ResultCache
from .checker import CheckConfig, check_target, dedupe_key
from .models import CheckResult, LinkRef, Status


def run_checks(
    refs: list[LinkRef],
    config: CheckConfig,
    *,
    concurrency: int = 16,
    ignore_patterns: list[str] | None = None,
    cache: ResultCache | None = None,
) -> list[CheckResult]:
    """Check every unique target in ``refs``; occurrences ride along."""
    patterns = [re.compile(p) for p in (ignore_patterns or [])]

    groups: dict[str, list[LinkRef]] = {}
    order: list[str] = []
    for ref in refs:
        key = dedupe_key(ref, config)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(ref)

    results: dict[str, CheckResult] = {}
    to_check: list[str] = []
    for key in order:
        representative = groups[key][0]
        if any(p.search(representative.url) for p in patterns):
            results[key] = CheckResult(url=representative.url, status=Status.SKIPPED,
                                       reason="matched an --ignore pattern")
            continue
        if cache is not None and key.startswith(("http://", "https://")):
            cached = cache.get(key)
            if cached is not None:
                results[key] = cached
                continue
        to_check.append(key)

    def work(key: str) -> tuple[str, CheckResult]:
        return key, check_target(groups[key][0], config)

    if to_check:
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            for key, result in pool.map(work, to_check):
                results[key] = result
                if cache is not None and result.url.startswith(("http://", "https://")):
                    cache.put(result)
    if cache is not None:
        cache.save()

    ordered = [results[key] for key in order]
    for key in order:
        results[key].occurrences = groups[key]
        results[key].is_slow = bool(
            results[key].elapsed_ms is not None
            and results[key].elapsed_ms > config.slow_ms
            and results[key].status in (Status.OK, Status.REDIRECTED)
        )
    rank = {Status.DEAD: 0, Status.REDIRECTED: 1, Status.SKIPPED: 2, Status.OK: 3}
    ordered.sort(key=lambda r: (rank[r.status], r.url.lower()))
    return ordered


def summarise(results: list[CheckResult]) -> dict[str, int]:
    summary = {"total": len(results), "ok": 0, "dead": 0, "redirected": 0, "skipped": 0, "slow": 0}
    for result in results:
        summary[result.status.value] += 1
        if result.is_slow:
            summary["slow"] += 1
    return summary
