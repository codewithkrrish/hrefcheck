"""Command line entry point. Thin on purpose: parse, delegate, set exit code.

Exit codes: 0 = clean, 1 = dead links found (or a --fail-on condition),
2 = usage / IO error.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .cache import DEFAULT_TTL_SECONDS, ResultCache, default_cache_path
from .checker import DEFAULT_USER_AGENT, CheckConfig
from .engine import run_checks, summarise
from .extract import ExtractError, extract_from_path, extract_from_sitemap
from .models import LinkRef
from .report import render_json, render_markdown, render_text

EXIT_CLEAN = 0
EXIT_DEAD = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hrefcheck",
        description="Audit dead links in Markdown, HTML, folders, and sitemaps.",
    )
    parser.add_argument("inputs", nargs="+", metavar="INPUT",
                        help="files, folders, a sitemap URL, or a single URL to check")
    parser.add_argument("--sitemap", action="store_true",
                        help="treat URL inputs as sitemaps (auto-detected for .xml URLs)")
    parser.add_argument("--format", choices=("text", "json", "markdown"), default="text",
                        help="report format (default: text)")
    parser.add_argument("--output", metavar="FILE", help="write the report to FILE instead of stdout")
    parser.add_argument("--force", action="store_true", help="overwrite --output if it exists")
    parser.add_argument("--include-ok", action="store_true", help="list healthy links too")
    parser.add_argument("--ignore", action="append", default=[], metavar="REGEX",
                        help="skip links matching REGEX (repeatable)")
    parser.add_argument("--base-url", metavar="URL",
                        help="resolve relative/root-relative links against this site URL")
    parser.add_argument("--timeout", type=float, default=10.0, metavar="SECONDS",
                        help="per-request timeout (default: 10)")
    parser.add_argument("--concurrency", type=int, default=16, metavar="N",
                        help="parallel checks (default: 16)")
    parser.add_argument("--max-redirects", type=int, default=10, metavar="N",
                        help="redirect hops to follow before calling a link dead (default: 10)")
    parser.add_argument("--retries", type=int, default=1, metavar="N",
                        help="extra attempts for timeouts and 429/502/503/504 (default: 1)")
    parser.add_argument("--slow-ms", type=float, default=2000.0, metavar="MS",
                        help="flag healthy links slower than this (default: 2000)")
    parser.add_argument("--fail-on", default="dead", metavar="LIST",
                        help="comma list that fails the run: dead,redirected,slow (default: dead)")
    parser.add_argument("--cache-file", metavar="FILE",
                        help="cache file (default: ~/.cache/hrefcheck/cache.json)")
    parser.add_argument("--cache-ttl", type=float, default=DEFAULT_TTL_SECONDS / 3600, metavar="HOURS",
                        help="how long cached verdicts stay fresh (default: 24)")
    parser.add_argument("--no-cache", action="store_true", help="do not read or write the cache")
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT, help="User-Agent header to send")
    parser.add_argument("--version", action="version", version=f"hrefcheck {__version__}")
    return parser


def _fetch_sitemap(url: str, config: CheckConfig, depth: int = 0) -> list[LinkRef]:
    """Fetch a sitemap; follow one level of sitemap-index nesting."""
    request = urllib.request.Request(url, headers={"User-Agent": config.user_agent})
    try:
        with urllib.request.urlopen(request, timeout=config.timeout) as response:
            xml_text = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ExtractError(f"could not fetch sitemap {url}: {exc}") from exc
    refs = extract_from_sitemap(xml_text, url)
    if depth == 0 and "<sitemapindex" in xml_text.lower():
        nested: list[LinkRef] = []
        for ref in refs:
            nested.extend(_fetch_sitemap(ref.url, config, depth=1))
        return nested
    return refs


def collect_refs(inputs: list[str], *, force_sitemap: bool, config: CheckConfig) -> list[LinkRef]:
    refs: list[LinkRef] = []
    for item in inputs:
        if item.startswith(("http://", "https://")):
            if force_sitemap or item.split("?")[0].endswith(".xml"):
                refs.extend(_fetch_sitemap(item, config))
            else:
                refs.append(LinkRef(url=item, source="(command line)"))
        else:
            refs.extend(extract_from_path(Path(item)))
    return refs


def _write_output(path: Path, content: str, force: bool) -> None:
    if path.exists() and not force:
        raise ExtractError(f"{path} already exists (pass --force to overwrite)")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    fail_on = {part.strip() for part in args.fail_on.split(",") if part.strip()}
    if not fail_on <= {"dead", "redirected", "slow"}:
        print("hrefcheck: --fail-on accepts only dead,redirected,slow", file=sys.stderr)
        return EXIT_USAGE
    if args.timeout <= 0 or args.concurrency < 1 or args.max_redirects < 0 or args.retries < 0:
        print("hrefcheck: --timeout/--concurrency must be positive; "
              "--max-redirects/--retries cannot be negative", file=sys.stderr)
        return EXIT_USAGE
    for pattern in args.ignore:
        try:
            re.compile(pattern)
        except re.error as exc:
            print(f"hrefcheck: bad --ignore pattern {pattern!r}: {exc}", file=sys.stderr)
            return EXIT_USAGE

    config = CheckConfig(
        timeout=args.timeout,
        max_redirects=args.max_redirects,
        retries=args.retries,
        slow_ms=args.slow_ms,
        user_agent=args.user_agent,
        base_url=args.base_url,
    )
    try:
        refs = collect_refs(args.inputs, force_sitemap=args.sitemap, config=config)
    except ExtractError as exc:
        print(f"hrefcheck: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if not refs:
        print("hrefcheck: no links found in the given inputs", file=sys.stderr)
        return EXIT_CLEAN

    cache = None
    if not args.no_cache:
        cache_path = Path(args.cache_file) if args.cache_file else default_cache_path()
        cache = ResultCache(cache_path, ttl_seconds=args.cache_ttl * 3600)

    results = run_checks(refs, config, concurrency=args.concurrency,
                         ignore_patterns=args.ignore, cache=cache)
    renderers = {
        "text": lambda: render_text(results, include_ok=args.include_ok),
        "json": lambda: render_json(results),
        "markdown": lambda: render_markdown(results, include_ok=args.include_ok),
    }
    report = renderers[args.format]()
    try:
        if args.output:
            _write_output(Path(args.output), report, args.force)
            summary = summarise(results)
            print(f"hrefcheck: wrote {args.output} "
                  f"({summary['dead']} dead of {summary['total']} unique links)")
        else:
            sys.stdout.write(report)
    except (ExtractError, OSError) as exc:
        print(f"hrefcheck: {exc}", file=sys.stderr)
        return EXIT_USAGE

    summary = summarise(results)
    if any(summary[name] > 0 for name in fail_on):
        return EXIT_DEAD
    return EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
