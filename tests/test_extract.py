import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hrefcheck.extract import anchors_in_text, extract_from_sitemap, extract_from_text, slugify_heading


class ExtractTests(unittest.TestCase):
    def urls(self, text):
        return [(r.url, r.line) for r in extract_from_text(text, "doc.md")]

    def test_markdown_inline_image_and_title(self):
        text = 'See [docs](https://example.com/a) and ![img](pic.png "a title").'
        self.assertEqual(self.urls(text), [("https://example.com/a", 1), ("pic.png", 1)])

    def test_reference_definition_and_autolink(self):
        text = "[x][ref]\n\n[ref]: https://example.com/ref\n<https://example.com/auto>"
        self.assertEqual(
            self.urls(text),
            [("https://example.com/ref", 3), ("https://example.com/auto", 4)],
        )

    def test_html_attributes(self):
        text = """<a href="/about">a</a> <img src='logo.png'> <a href=https://example.com/bare>x</a>"""
        self.assertEqual(
            [u for u, _ in self.urls(text)],
            ["/about", "logo.png", "https://example.com/bare"],
        )

    def test_bare_url_trailing_punctuation_trimmed(self):
        self.assertEqual(self.urls("Read https://example.com/post, then rest."),
                         [("https://example.com/post", 1)])

    def test_code_fence_ignored(self):
        text = "```\n[example](https://example.com/fake)\n```\n[real](https://example.com/real)"
        self.assertEqual(self.urls(text), [("https://example.com/real", 4)])

    def test_same_link_twice_on_one_line_deduped(self):
        text = "[a](https://example.com) https://example.com"
        self.assertEqual(len(self.urls(text)), 1)

    def test_relative_and_anchor_links_kept(self):
        text = "[guide](./guide.md#setup) [top](#intro) [mail](mailto:a@b.c)"
        self.assertEqual([u for u, _ in self.urls(text)],
                         ["./guide.md#setup", "#intro", "mailto:a@b.c"])

    def test_sitemap_locs(self):
        xml = "<urlset><url><loc>https://example.com/</loc></url>" \
              "<url><loc> https://example.com/a </loc></url></urlset>"
        refs = extract_from_sitemap(xml, "https://example.com/sitemap.xml")
        self.assertEqual([r.url for r in refs], ["https://example.com/", "https://example.com/a"])

    def test_heading_slugs_and_duplicates(self):
        text = "# Hello, World!\n## Setup & Go\n## Setup & Go\n<div id=\"custom\"></div>"
        self.assertEqual(slugify_heading("Hello, World!"), "hello-world")
        self.assertEqual(anchors_in_text(text),
                         {"hello-world", "setup--go", "setup--go-1", "custom"})


if __name__ == "__main__":
    unittest.main()
