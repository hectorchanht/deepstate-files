"""Offline checks: every record can be published, the built site has no dead inner link, and the watcher
files only new, real releases. Run: npm test"""
import contextlib
import html.parser
import io
import json
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
import build  # noqa: E402
import watch  # noqa: E402


class Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs.append(dict(attrs).get("href", ""))


class Records(unittest.TestCase):
    def test_every_record_can_be_published(self):
        topics, records = build.load()
        topic_ids = {t["id"] for t in topics}
        self.assertGreater(len(records), 40)
        self.assertEqual(len({r["id"] for r in records}), len(records), "two records share an id")
        for r in records:
            with self.subTest(record=r["id"]):
                self.assertTrue(os.path.exists(os.path.join(ROOT, "src", "records", r["id"] + ".json")), "file name is not the id")
                self.assertIn(r["topic"], topic_ids)
                self.assertIn(r["status"], build.STATUS)
                self.assertIn(r["kind"], ("document", "claim"))
                date.fromisoformat(r["date"])
                self.assertTrue(r["title"].strip() and r["summary"].strip())
                self.assertTrue(r["sources"], "no source, but the site says every file cites one")
                for s in r["sources"]:
                    self.assertRegex(s["url"], r"^https?://[^\s/]+\.")
                    self.assertTrue(s["label"].strip())


class Site(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dist = os.path.join(tmp.name, "dist")
        with mock.patch.object(build, "DIST", cls.dist), contextlib.redirect_stdout(io.StringIO()):
            build.main()
        cls.topics, cls.records = build.load()

    def read(self, path):
        with open(os.path.join(self.dist, path), encoding="utf-8") as f:
            return f.read()

    def test_every_record_has_a_page_with_its_sources(self):
        for r in self.records:
            with self.subTest(record=r["id"]):
                page = self.read(f"files/{r['id']}/index.html")
                self.assertIn(build.esc(r["title"]), page)
                self.assertIn(build.STATUS[r["status"]][0], page)
                for s in r["sources"]:
                    self.assertIn(f'href="{build.esc(s["url"])}"', page)

    def test_only_unreviewed_records_carry_the_pending_badge(self):
        for r in self.records:
            with self.subTest(record=r["id"]):
                self.assertEqual("PENDING REVIEW" in self.read(f"files/{r['id']}/index.html"), not r.get("reviewed"))

    def test_no_dead_inner_link(self):
        for folder, _, files in os.walk(self.dist):
            for name in files:
                if not name.endswith(".html"):
                    continue
                parser = Links()
                # The search page builds its result links in a script; the parser reads markup only.
                parser.feed(self.read(os.path.relpath(os.path.join(folder, name), self.dist)))
                self.assertTrue(parser.hrefs)
                for href in parser.hrefs:
                    if href.startswith("/"):
                        self.assertTrue(os.path.exists(os.path.join(self.dist, href.strip("/"), "index.html")), f"{folder}/{name} -> {href}")

    def test_sitemap_and_feed_list_the_records(self):
        locs = {e.text for e in ET.fromstring(self.read("sitemap.xml").encode()).iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")}
        for r in self.records:
            self.assertIn(f"{build.BASE}/files/{r['id']}/", locs)
        links = [e.findtext("link") for e in ET.fromstring(self.read("feed.xml").encode()).iter("item")]
        newest = sorted(self.records, key=lambda r: r["date"], reverse=True)[0]
        self.assertEqual(links[0], f"{build.BASE}/files/{newest['id']}/")

    def test_search_index_holds_every_record(self):
        index = json.loads(re.search(r"const IDX=(\[.*\]);\n", self.read("search/index.html")).group(1).replace("<\\/", "</"))
        self.assertEqual({x["id"] for x in index}, {r["id"] for r in self.records})

    def test_outside_text_is_shown_as_text(self):
        r = {**self.records[0], "title": "<img src=x onerror=alert(1)>", "summary": "<script>alert(1)</script>"}
        page = build.build_record(r, self.topics)
        self.assertNotIn("<img src=x", page)
        self.assertNotIn("<script>", page)


class Watcher(unittest.TestCase):
    PAGE = """
      <a href="/foia/">Freedom of Information Act</a>
      <a href="/release/epstein-records-released/">Epstein records <b>released</b> today</a>
      <a href="/release/epstein-records-released/">Epstein records released today, again</a>
      <a href="/release/jfk-files-known/">JFK files we already hold</a>
      <a href="/release/budget-hearing-notice/">Budget hearing notice for members</a>"""

    def test_scrape_keeps_only_new_matching_releases(self):
        with mock.patch.object(watch, "fetch", return_value=self.PAGE):
            found = watch.scrape_links("https://a.test/news", "https://a.test", {"https://a.test/release/jfk-files-known"})
        self.assertEqual([f["url"] for f in found], ["https://a.test/release/epstein-records-released/"])
        self.assertEqual(found[0]["title"], "Epstein records released today")

    def test_doj_feed(self):
        feed = json.dumps({"results": [
            {"title": "Maxwell &amp; others: records", "url": "/opa/pr/maxwell", "date": "2026-02-03T00:00"},
            {"title": "Local fraud plea", "url": "/opa/pr/fraud", "date": "2026-02-03"}]})
        with mock.patch.object(watch, "fetch", return_value=feed):
            found = watch.check_doj(set())
            self.assertEqual(watch.check_doj({"https://www.justice.gov/opa/pr/maxwell"}), [])
        self.assertEqual([(f["title"], f["url"], f["date"]) for f in found],
                         [("Maxwell & others: records", "https://www.justice.gov/opa/pr/maxwell", "2026-02-03")])

    def test_a_dead_source_does_not_stop_the_run(self):
        with mock.patch.object(watch, "fetch", side_effect=OSError("down")), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(watch.check_doj(set()), [])
            self.assertEqual(watch.scrape_links("https://a.test", "https://a.test", set()), [])

    def test_a_filed_record_waits_for_review_builds_and_is_filed_once(self):
        item = {"title": "Epstein Records: Part 1", "url": "https://a.test/r/1", "date": "2026-02-03", "via": "test", "keywords": ["epstein"]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(watch, "REC", tmp):
            rid = watch.file_record(item)
            self.assertEqual(rid, "watch-epstein-records-part-1")
            self.assertIsNone(watch.file_record(item))
            self.assertIn("https://a.test/r/1", watch.known_urls())
            with open(os.path.join(tmp, rid + ".json"), encoding="utf-8") as f:
                record = json.load(f)
        self.assertIs(record["reviewed"], False)
        self.assertIn("PENDING REVIEW", build.build_record(record, build.load()[0]))


if __name__ == "__main__":
    unittest.main()
