"""Check visible project counts and links against the packaged catalog."""

from html.parser import HTMLParser
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from hishub.catalog import load
from tools.render_catalog import render, heatmap


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if values.get("id"):
            self.ids.add(values["id"])


class Documentation(unittest.TestCase):
    def test_catalog_matches_release(self):
        saved = Path("docs/tasks.md").read_text(encoding="utf-8")
        self.assertEqual(render(), saved)
        for row in load("tasks.csv"):
            self.assertEqual(saved.count("`" + row["id"] + "`"), 1, row["id"])

    def test_charts(self):
        for lang in ("en", "zh"):
            actual = Path("docs/assets/hospitals-" + lang + ".svg").read_text(encoding="utf8")
            self.assertEqual(actual, heatmap(lang == "zh"))
            image = ElementTree.fromstring(actual)
            self.assertEqual(
                len([e for e in image.iter() if e.tag.endswith("rect") and e.get("width") == "102"]), 54
            )
            self.assertNotIn("<script", actual)

    def test_category_links_and_counts(self):
        for name in ("README.md", "README.zh-CN.md"):
            page = Path(name).read_text(encoding="utf8")
            for category in load("categories.csv"):
                code = category["code"].lower()
                link = (
                    "(docs/tasks.md#cat-"
                    + code
                    + ") | "
                    + category["tasks"]
                    + " | "
                    + category["workflows"]
                    + " |"
                )
                self.assertEqual(page.count(link), 1, (name, link))
            for item in (
                "500",
                "54",
                "1,856",
                "1,688",
                "9,604",
                "7,444",
                "7,134",
                "HIS-Hub-Atlas-v0.2.0.html",
            ):
                self.assertIn(item, page)

    def test_local_links(self):
        for path in [*Path(".").glob("*.md"), *Path("docs").rglob("*.md")]:
            text = path.read_text(encoding="utf8")
            links = re.findall(r"\]\(([^)]+)\)", text)
            self.assertGreater(len(links), 0, path)
            for link in links:
                parts = urlsplit(link)
                if parts.scheme:
                    self.assertEqual(parts.scheme, "https")
                    self.assertNotIn("Haoqin860/HIS-Gym/", parts.path)
                    continue
                with self.subTest(path=path, link=link):
                    target = (path.parent / unquote(parts.path) if parts.path else path).resolve()
                    self.assertTrue(target.is_relative_to(Path.cwd()))
                    self.assertTrue(target.exists(), target)
                    if parts.fragment:
                        parser = Anchors()
                        parser.feed(target.read_text(encoding="utf8"))
                        self.assertIn(unquote(parts.fragment), parser.ids)
