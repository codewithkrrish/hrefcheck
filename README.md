# hrefcheck

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)

Dead-link auditor for Markdown, HTML, folders, and sitemaps. Point it at your
docs, it pulls out every link, checks them all at once, and tells you which
ones are dead, which ones redirect somewhere new, and exactly which
`file:line` each bad link lives on.

I kept shipping README links that had quietly rotted — a moved docs page
here, a renamed repo there — and finding out from a stranger's issue instead
of from my own CI. The link checkers I tried either needed a pile of
dependencies, only understood HTML, or reported a URL with no hint of where
in my docs it came from. So hrefcheck is stdlib-only, reads Markdown and
HTML, and every result carries its locations.

## What it checks

- **Markdown** — inline links, images, reference definitions, autolinks,
  bare URLs. Links inside code fences are ignored, because examples are not
  real links.
- **HTML** — `href` and `src` attributes.
- **Relative links** — resolved against the file they appear in and checked
  on disk, including `#anchor` targets against real headings (GitHub-style
  slugs, duplicates included) and HTML `id`/`name` attributes.
- **Sitemaps** — pass a sitemap URL (`.xml` is auto-detected) and every
  `<loc>` gets checked; sitemap indexes are followed one level deep.
- **Redirects** — followed hop by hop, and the full chain is reported so you
  can update the link to its final home instead of relying on the redirect.
- **Slow links** — healthy but sluggish links get flagged separately.

Servers that refuse `HEAD` requests (403/405/501 — a lot of CDNs do) are
retried with `GET` automatically. Timeouts and 429/502/503/504 get one retry
by default, so a single network blip does not fail your docs build.

## Install

```bash
pip install git+https://github.com/codewithkrrish/hrefcheck.git
```

Python 3.10+, no third-party dependencies. Or run it without installing:

```bash
git clone https://github.com/codewithkrrish/hrefcheck.git
cd hrefcheck
PYTHONPATH=src python3 -m hrefcheck docs/
```

## Usage

```bash
hrefcheck README.md                 # one file
hrefcheck docs/                     # a whole folder (recursive)
hrefcheck https://example.com/sitemap.xml
hrefcheck README.md docs/ --format markdown --output link-report.md
hrefcheck docs/ --ignore "localhost|staging" --timeout 5 --concurrency 32
hrefcheck site/ --base-url https://example.com   # check /root-relative links
```

Example output:

```text
hrefcheck: 5 unique links — 2 ok, 1 dead, 1 redirected, 1 skipped, 0 slow

Dead (1)
  https://example.com/old-guide  [HTTP 404]
    at docs/guide.md:14
    at README.md:32

Redirected (update these to the final URL) (1)
  https://example.com/blog  [-> https://example.com/articles  212 ms]
    at docs/index.md:8

Skipped (1)
  mailto:hello@example.com  [mailto: links are not checked]
    at README.md:90

Slow (1)
  https://cdn.example.com/big-manual.pdf  [3410 ms (slow)]
    at docs/downloads.md:5
```

## Options

| Option | Default | What it does |
| --- | --- | --- |
| `--format text\|json\|markdown` | `text` | Report format. JSON is made for tooling, Markdown for pasting into a PR. |
| `--output FILE` | stdout | Write the report to a file (refuses to overwrite without `--force`). |
| `--include-ok` | off | List healthy links too, not just problems and slow ones. |
| `--ignore REGEX` | — | Skip matching links. Repeatable. |
| `--base-url URL` | — | Resolve relative and `/root-relative` links against a live site instead of disk. |
| `--timeout SECONDS` | `10` | Per-request timeout. |
| `--concurrency N` | `16` | Parallel checks. |
| `--max-redirects N` | `10` | Hops to follow before a link counts as dead. |
| `--retries N` | `1` | Extra attempts for timeouts and 429/502/503/504. |
| `--slow-ms MS` | `2000` | Flag healthy links slower than this. |
| `--fail-on LIST` | `dead` | Comma list that fails the run: `dead,redirected,slow`. |
| `--cache-ttl HOURS` | `24` | How long cached verdicts stay fresh. |
| `--cache-file FILE` | `~/.cache/hrefcheck/cache.json` | Where the cache lives. |
| `--no-cache` | off | Ignore the cache completely. |
| `--sitemap` | off | Treat URL inputs as sitemaps even without `.xml`. |
| `--user-agent TEXT` | `hrefcheck/1.0 ...` | Some sites block unknown agents; set a browser one if you must. |

## Exit codes (for CI)

- `0` — clean (or nothing in `--fail-on` was found)
- `1` — dead links found, or another `--fail-on` condition hit
- `2` — usage or IO error (missing input, bad flag, unwritable report)

```yaml
# GitHub Actions
- name: Check links
  run: |
    pip install git+https://github.com/codewithkrrish/hrefcheck.git
    hrefcheck README.md docs/ --ignore "localhost"
```

## Caching

HTTP verdicts are cached on disk for 24 hours by default, so re-runs and CI
retries do not hammer every site again. Local-file and anchor checks are
never cached — a file appearing or disappearing should show up immediately.
A corrupt cache file is treated as empty rather than crashing the run.

## Limitations

Honest list, because link checking has sharp edges:

- Extraction is regex-based, not a full Markdown/HTML parser. That keeps the
  tool dependency-free and covers the link shapes people actually write, but
  links assembled by templates or JavaScript at render time are invisible.
- A `200` means the server answered, not that the page still says what you
  linked to. Soft-404 pages ("sorry, moved!") with a 200 status pass.
- Bot walls (Cloudflare challenges and friends) can make a live link look
  dead from CI. `--ignore` those hosts or set `--user-agent`.
- Root-relative links (`/about`) need `--base-url`; without a site root
  there is nothing honest to check them against, so they are reported as
  skipped instead of guessed at.

## Project structure

```text
src/hrefcheck/
  extract.py   link + anchor extraction from Markdown/HTML/sitemaps
  checker.py   one target: HTTP, local file, or anchor verdict
  engine.py    dedupe occurrences, run checks concurrently, summarise
  cache.py     TTL disk cache with atomic writes
  report.py    text / JSON / Markdown reports
  cli.py       argument parsing and exit codes (thin on purpose)
tests/         unittest suite with a local stub HTTP server (no network)
```

## Development

```bash
PYTHONPATH=src:tests python3 -m unittest discover -s tests
# or, if you have pytest:
python3 -m pytest
```

## License

MIT — see [LICENSE](LICENSE).

Built by [Krrish](https://github.com/codewithkrrish) ·
[Instagram @espreesio](https://www.instagram.com/espreesio)
