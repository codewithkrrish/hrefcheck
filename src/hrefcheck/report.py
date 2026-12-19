"""Text, JSON, and Markdown reports. Dead links first — that is the point."""

from __future__ import annotations

import json

from .engine import summarise
from .models import CheckResult, Status

_GROUPS: list[tuple[Status, str]] = [
    (Status.DEAD, "Dead"),
    (Status.REDIRECTED, "Redirected (update these to the final URL)"),
    (Status.SKIPPED, "Skipped"),
    (Status.OK, "OK"),
]


def _detail(result: CheckResult) -> str:
    bits: list[str] = []
    if result.reason:
        bits.append(result.reason)
    if result.final_url and result.status is Status.REDIRECTED:
        bits.append(f"-> {result.final_url}")
    if result.elapsed_ms is not None and result.status in (Status.OK, Status.REDIRECTED):
        bits.append(f"{result.elapsed_ms:.0f} ms" + (" (slow)" if result.is_slow else ""))
    if result.from_cache:
        bits.append("cached")
    return "  ".join(bits)


def render_text(results: list[CheckResult], *, include_ok: bool = False) -> str:
    summary = summarise(results)
    lines = [
        f"hrefcheck: {summary['total']} unique links — "
        f"{summary['ok']} ok, {summary['dead']} dead, {summary['redirected']} redirected, "
        f"{summary['skipped']} skipped, {summary['slow']} slow",
        "",
    ]
    for status, title in _GROUPS:
        group = [r for r in results if r.status is status]
        if status is Status.OK and not include_ok:
            # Slow-but-alive links still deserve a line even when OK is hidden.
            group = [r for r in group if r.is_slow]
            title = "Slow"
        if not group:
            continue
        lines.append(f"{title} ({len(group)})")
        for result in group:
            detail = _detail(result)
            lines.append(f"  {result.url}" + (f"  [{detail}]" if detail else ""))
            if len(result.redirect_chain) > 1:
                lines.append(f"    chain: {' -> '.join(result.redirect_chain + [result.final_url or ''])}")
            for ref in result.occurrences:
                lines.append(f"    at {ref.location}")
        lines.append("")
    if summary["dead"] == 0:
        lines.append("No dead links.")
    return "\n".join(lines).rstrip() + "\n"


def render_json(results: list[CheckResult]) -> str:
    payload = {"summary": summarise(results), "results": [r.to_dict() for r in results]}
    return json.dumps(payload, indent=2) + "\n"


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|")


def render_markdown(results: list[CheckResult], *, include_ok: bool = False) -> str:
    summary = summarise(results)
    lines = [
        "# Link check report",
        "",
        f"**{summary['total']} unique links** — {summary['ok']} ok, "
        f"{summary['dead']} dead, {summary['redirected']} redirected, "
        f"{summary['skipped']} skipped, {summary['slow']} slow.",
        "",
    ]
    for status, title in _GROUPS:
        group = [r for r in results if r.status is status]
        if status is Status.OK and not include_ok:
            group = [r for r in group if r.is_slow]
            title = "Slow"
        if not group:
            continue
        lines += [f"## {title} ({len(group)})", "", "| Link | Detail | Found at |", "| --- | --- | --- |"]
        for result in group:
            locations = "<br>".join(_md_escape(ref.location) for ref in result.occurrences)
            lines.append(
                f"| {_md_escape(result.url)} | {_md_escape(_detail(result))} | {locations} |"
            )
        lines.append("")
    if summary["dead"] == 0:
        lines.append("No dead links.")
    return "\n".join(lines).rstrip() + "\n"
