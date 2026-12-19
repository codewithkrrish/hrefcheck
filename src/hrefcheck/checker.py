"""Checking one unique target: http(s), local files, and in-page anchors.

HTTP behaviour worth knowing:
- HEAD first; if the server refuses HEAD (403/405/501 — plenty of CDNs do),
  retry that hop with GET and close the body immediately.
- Redirects are followed by hand so the whole chain can be reported.
  303 switches to GET, per RFC 9110; the rest keep the method.
- 502/503/504 and timeouts get ``retries`` extra attempts, because one
  blip in CI should not fail a docs build.
"""

from __future__ import annotations

import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .extract import anchors_in_text
from .models import CheckResult, LinkRef, Status

REDIRECT_CODES = {301, 302, 303, 307, 308}
HEAD_REFUSED_CODES = {403, 405, 501}
TRANSIENT_CODES = {429, 502, 503, 504}
SKIP_SCHEMES = {"mailto", "tel", "sms", "javascript", "data", "blob", "ftp", "ssh", "git"}
DEFAULT_USER_AGENT = "hrefcheck/1.0 (+https://github.com/codewithkrrish/hrefcheck)"


@dataclass
class CheckConfig:
    timeout: float = 10.0
    max_redirects: int = 10
    retries: int = 1
    slow_ms: float = 2000.0
    user_agent: str = DEFAULT_USER_AGENT
    base_url: str | None = None  # resolve relative links against this instead of disk


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN202
        return None  # surface 3xx as HTTPError so we can record the chain


_OPENER = urllib.request.build_opener(_NoRedirect)


def _request_once(url: str, method: str, config: CheckConfig) -> tuple[int, str | None]:
    """One HTTP hop. Returns (status, Location header or None)."""
    request = urllib.request.Request(
        url, method=method, headers={"User-Agent": config.user_agent, "Accept": "*/*"}
    )
    try:
        with _OPENER.open(request, timeout=config.timeout) as response:
            return response.status, response.headers.get("Location")
    except urllib.error.HTTPError as exc:
        # 3xx/4xx/5xx all arrive here with the no-redirect handler.
        location = exc.headers.get("Location") if exc.headers else None
        exc.close()
        return exc.code, location


def _check_http(url: str, config: CheckConfig) -> CheckResult:
    started = time.perf_counter()
    chain: list[str] = []
    current = url
    method = "HEAD"
    last_reason = ""
    attempts_left = config.retries + 1

    while attempts_left > 0:
        attempts_left -= 1
        chain = []
        current = url
        method = "HEAD"
        try:
            while True:
                status, location = _request_once(current, method, config)
                if method == "HEAD" and status in HEAD_REFUSED_CODES:
                    method = "GET"
                    status, location = _request_once(current, method, config)
                if status in REDIRECT_CODES and location:
                    if len(chain) >= config.max_redirects:
                        return _finish(url, Status.DEAD, started, status, current, chain,
                                       f"more than {config.max_redirects} redirects")
                    chain.append(current)
                    nxt = urllib.parse.urljoin(current, location)
                    if status == 303:
                        method = "GET"
                    if nxt in chain or nxt == current:
                        return _finish(url, Status.DEAD, started, status, nxt, chain,
                                       "redirect loop")
                    current = nxt
                    continue
                if status in TRANSIENT_CODES and attempts_left > 0:
                    last_reason = f"HTTP {status}"
                    break  # retry the whole chain
                if 200 <= status < 300:
                    verdict = Status.REDIRECTED if chain else Status.OK
                    return _finish(url, verdict, started, status, current, chain, "")
                if status in REDIRECT_CODES:
                    return _finish(url, Status.DEAD, started, status, current, chain,
                                   "redirect without a Location header")
                return _finish(url, Status.DEAD, started, status, current, chain, f"HTTP {status}")
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
            reason = _describe_network_error(exc, config)
            last_reason = reason
            if attempts_left <= 0:
                return _finish(url, Status.DEAD, started, None, current, chain, reason)
        if attempts_left > 0:
            time.sleep(0.5)
    return _finish(url, Status.DEAD, started, None, current, chain, last_reason or "request failed")


def _describe_network_error(exc: BaseException, config: CheckConfig) -> str:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return f"timed out after {config.timeout:g}s"
    if isinstance(exc, urllib.error.URLError):
        inner = exc.reason
        if isinstance(inner, (TimeoutError, socket.timeout)):
            return f"timed out after {config.timeout:g}s"
        if isinstance(inner, socket.gaierror):
            return "DNS lookup failed"
        return f"connection failed: {inner}"
    return f"connection failed: {exc}"


def _finish(url, status, started, http_status, final_url, chain, reason) -> CheckResult:  # noqa: ANN001, ANN202
    return CheckResult(
        url=url,
        status=status,
        http_status=http_status,
        final_url=final_url if final_url != url else None,
        redirect_chain=chain,
        elapsed_ms=(time.perf_counter() - started) * 1000,
        reason=reason,
    )


def _check_anchor(fragment: str, target_text: str | None, url: str) -> CheckResult:
    if not fragment:
        return CheckResult(url=url, status=Status.OK)
    if target_text is None:
        return CheckResult(url=url, status=Status.SKIPPED, reason="anchor target not readable")
    if urllib.parse.unquote(fragment) in anchors_in_text(target_text):
        return CheckResult(url=url, status=Status.OK)
    return CheckResult(url=url, status=Status.DEAD, reason=f"no heading or id matches #{fragment}")


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def check_target(ref: LinkRef, config: CheckConfig) -> CheckResult:
    """Check one unique target. ``ref`` is a representative occurrence,
    needed so relative links and bare anchors resolve against their file."""
    url = ref.url.strip()
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()

    if scheme in SKIP_SCHEMES:
        return CheckResult(url=url, status=Status.SKIPPED, reason=f"{scheme}: links are not checked")
    if scheme in ("http", "https"):
        return _check_http(url, config)
    if url.startswith("//"):
        return _check_http("https:" + url, config)
    if url.startswith("#"):
        source_path = Path(ref.source)
        text = _read_text(source_path) if source_path.is_file() else None
        return _check_anchor(url[1:], text, url)

    # Relative or root-relative reference.
    if config.base_url:
        return _check_http(urllib.parse.urljoin(config.base_url, url), config)
    if scheme == "file":
        target = Path(urllib.parse.unquote(parsed.path))
    elif scheme:
        return CheckResult(url=url, status=Status.SKIPPED, reason=f"{scheme}: links are not checked")
    else:
        raw_path = urllib.parse.unquote(parsed.path)
        if raw_path.startswith("/"):
            # Root-relative with no base URL: cannot know the site root.
            return CheckResult(url=url, status=Status.SKIPPED,
                               reason="root-relative link (pass --base-url to check it)")
        target = (Path(ref.source).parent / raw_path) if raw_path else Path(ref.source)
    if not target.exists():
        return CheckResult(url=url, status=Status.DEAD, reason=f"file not found: {target}")
    if parsed.fragment and target.is_file():
        return _check_anchor(parsed.fragment, _read_text(target), url)
    return CheckResult(url=url, status=Status.OK)


def dedupe_key(ref: LinkRef, config: CheckConfig) -> str:
    """Identity for 'same target': absolute URLs share, relative ones resolve."""
    url = ref.url.strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() in ("http", "https"):
        return url
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("#"):
        return f"{ref.source}{url}"
    if config.base_url and not parsed.scheme:
        return urllib.parse.urljoin(config.base_url, url)
    if parsed.scheme:
        return url
    resolved = (Path(ref.source).parent / urllib.parse.unquote(parsed.path)).resolve()
    return f"{resolved}#{parsed.fragment}" if parsed.fragment else str(resolved)
