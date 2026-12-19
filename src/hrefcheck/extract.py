"""Pull links (with file:line locations) out of Markdown, HTML, text, sitemaps.

I kept this deliberately regex-based instead of pulling in a Markdown parser:
hrefcheck has zero dependencies, and for link *finding* the regexes below
cover the shapes people actually write. The trade-off is documented in the
README (links built by templates at render time are invisible here).
"""

from __future__ import annotations

import re
from pathlib import Path

from .models import LinkRef

SUPPORTED_SUFFIXES = {".md", ".markdown", ".mdx", ".html", ".htm", ".txt", ".rst"}
SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "__pycache__", ".venv"}

# [text](url "optional title") and ![alt](url)
_MD_INLINE = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")
# [ref]: url
_MD_REF_DEF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?")
# <https://example.com>
_AUTOLINK = re.compile(r"<((?:https?|ftp)://[^>\s]+)>")
# href="..." / src='...' / href=bare
_HTML_ATTR = re.compile(r"""\b(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE)
# bare https://... in prose
_BARE_URL = re.compile(r"https?://[^\s<>\"'\)\]]+")
# <loc>https://...</loc> in a sitemap
_SITEMAP_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?"


class ExtractError(Exception):
    """An input path could not be read."""


def _clean(url: str) -> str:
    url = url.strip().strip("<>")
    # Bare URLs in a sentence drag their full stop along with them.
    while url and url[-1] in _TRAILING_PUNCT:
        url = url[:-1]
    return url


def extract_from_text(text: str, source: str) -> list[LinkRef]:
    """Extract every link in ``text``, one LinkRef per occurrence."""
    refs: list[LinkRef] = []
    seen_on_line: set[tuple[int, str]] = set()

    def add(url: str, line_no: int) -> None:
        url = _clean(url)
        if not url or (line_no, url) in seen_on_line:
            return
        seen_on_line.add((line_no, url))
        refs.append(LinkRef(url=url, source=source, line=line_no))

    in_fence = False
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue  # example links inside code blocks are not real links
        for match in _MD_INLINE.finditer(line):
            add(match.group(1), line_no)
        ref_def = _MD_REF_DEF.match(line)
        if ref_def:
            add(ref_def.group(1), line_no)
        for match in _AUTOLINK.finditer(line):
            add(match.group(1), line_no)
        for match in _HTML_ATTR.finditer(line):
            add(next(g for g in match.groups() if g is not None), line_no)
        for match in _BARE_URL.finditer(line):
            add(match.group(0), line_no)
    return refs


def extract_from_sitemap(xml_text: str, source: str) -> list[LinkRef]:
    """Extract <loc> entries from sitemap XML (also works for sitemap indexes)."""
    return [LinkRef(url=_clean(m.group(1)), source=source) for m in _SITEMAP_LOC.finditer(xml_text)]


def iter_input_files(path: Path) -> list[Path]:
    """Expand a file or folder input into the files worth scanning."""
    if path.is_file():
        return [path]
    if path.is_dir():
        found: list[Path] = []
        for child in sorted(path.rglob("*")):
            if any(part in SKIP_DIRS or part.startswith(".") for part in child.relative_to(path).parts[:-1]):
                continue
            if child.is_file() and child.suffix.lower() in SUPPORTED_SUFFIXES:
                found.append(child)
        return found
    raise ExtractError(f"no such file or folder: {path}")


def extract_from_path(path: Path) -> list[LinkRef]:
    """Extract links from one file or every supported file under a folder."""
    refs: list[LinkRef] = []
    for file_path in iter_input_files(path):
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise ExtractError(f"could not read {file_path}: {exc.strerror or exc}") from exc
        refs.extend(extract_from_text(text, str(file_path)))
    return refs


def slugify_heading(heading: str) -> str:
    """GitHub-style heading anchor: lowercase, punctuation dropped, spaces -> '-'."""
    text = heading.strip().lower()
    text = re.sub(r"[`*_~]", "", text)
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    # GitHub replaces each space, so "Setup & Go" -> "setup--go" (the & vanishes).
    return re.sub(r"\s", "-", text)


def anchors_in_text(text: str) -> set[str]:
    """All anchor targets a Markdown/HTML document defines."""
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    for line in text.splitlines():
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$", line)
        if heading:
            slug = slugify_heading(heading.group(1))
            if slug:
                # GitHub numbers repeated headings: intro, intro-1, intro-2...
                seen = counts.get(slug, 0)
                anchors.add(slug if seen == 0 else f"{slug}-{seen}")
                counts[slug] = seen + 1
    for match in re.finditer(r"""\b(?:id|name)\s*=\s*(?:"([^"]+)"|'([^']+)')""", text, re.IGNORECASE):
        anchors.add(next(g for g in match.groups() if g is not None))
    return anchors
