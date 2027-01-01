"""Offline checks of what build.py puts on the pages, and of the search script, run in Node (npm test needs Node anyway).
An expectedFailure is a known bug: remove the mark with the fix."""
import json
import os
import re
import subprocess
import unittest
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from helper import build_into, links, read, record, temp_dir  # first: it puts build.py on the import path
import build

# Just enough browser for the search script: two elements and a query string.
BROWSER = """
const els={q:{value:'',addEventListener(){}},results:{innerHTML:''}};
globalThis.document={getElementById:id=>els[id]};
globalThis.location={search:'?q='+encodeURIComponent(%s)};
%s
process.stdout.write(els.results.innerHTML);
"""


class BuildOutput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.topics, cls.records = build.load()

    def search(self, query, records):
        """What the search page shows for ?q=<query>."""
        script = re.search(r"<script>(.*)</script>", build.build_search(records, self.topics), re.S).group(1)
        return subprocess.run(["node", "-"], input=BROWSER % (json.dumps(query), script),
                              capture_output=True, text=True, encoding="utf-8", check=True, timeout=30).stdout

    def test_topic_page_lists_each_of_its_records_under_its_kind(self):
        for t in self.topics:
            docs, claims = build.build_topic(t, self.records).split("CLAIMS VS. EVIDENCE")
            for kind, part in (("document", docs), ("claim", claims)):
                with self.subTest(topic=t["id"], kind=kind):
                    shown = [h for h in links(part) if h.startswith("/files/")]
                    want = [f"/files/{r['id']}/" for r in self.records if r["topic"] == t["id"] and r["kind"] == kind]
                    self.assertCountEqual(shown, want)

    def test_front_page_counts_and_newest_files(self):
        records = [record(f"r{i}", date=f"2026-01-0{i}", kind="claim" if i == 1 else "document") for i in range(1, 9)]
        page = build.build_index(self.topics, records)
        self.assertIn("<b>8</b><span>FILES", page)
        self.assertIn("<b>7</b><span>DOCUMENTS", page)
        self.assertIn('<span class="n">8 FILES', page)
        self.assertEqual([h for h in links(page) if h.startswith("/files/")], [f"/files/r{i}/" for i in range(8, 2, -1)])

    def test_reviews_are_shown_as_text_and_only_when_present(self):
        page = build.build_record(record(tldr="Short <b>", ai_summary="Long <script>"), self.topics)
        self.assertIn("Short &lt;b&gt;", page)
        self.assertIn("Long &lt;script&gt;", page)
        plain = build.build_record(record(), self.topics)
        self.assertNotIn("TL;DR", plain)
        self.assertNotIn("AI DOCUMENT REVIEW", plain)

    def test_rebuild_removes_the_page_of_a_removed_record(self):
        dist = os.path.join(temp_dir(self), "dist")
        os.makedirs(os.path.join(dist, "files", "gone"))
        build_into(dist)
        self.assertFalse(os.path.exists(os.path.join(dist, "files", "gone")))
        self.assertIn(f"Sitemap: {build.BASE}/sitemap.xml", read(dist, "robots.txt"))
        llms = read(dist, "llms.txt")
        for r in self.records:
            self.assertIn(f"]({build.BASE}/files/{r['id']}/) ({r['date']}) [{build.STATUS[r['status']][0]}]", llms)

    def test_feed_holds_the_newest_twenty_and_escapes_them(self):
        feed = build.build_feed(self.topics, [record(f"r{i:02}", title=f"A & <b> {i}", date=f"2026-01-{i:02}") for i in range(1, 26)])
        self.assertEqual([e.text for e in ET.fromstring(feed.encode()).iterfind("channel/item/title")],
                         [f"A & <b> {i}" for i in range(25, 5, -1)])

    def test_search_finds_by_title_summary_tag_and_topic(self):
        records = [record("by-title", title="Zebra report"), record("by-summary", summary="About a ZEBRA"),
                   record("by-tag", tags=["zebra"]), record("none")]
        self.assertEqual(links(self.search(" zebra ", records)), ["/files/by-title/", "/files/by-summary/", "/files/by-tag/"])
        title = next(t["title"] for t in self.topics if t["id"] == "epstein")
        self.assertEqual(len(links(self.search(title, records))), 4)
        self.assertIn("No files match", self.search("giraffe", records))
        self.assertEqual(self.search("", records), "")
        self.assertIn("at least 2 characters", self.search("z", records))

    def test_script_end_tag_in_a_record_does_not_break_search(self):
        r = record(summary="zebra </script> tail")
        self.assertEqual(build.build_search([r], self.topics).count("</script>"), 1)
        self.assertEqual(links(self.search("zebra", [r])), ["/files/r1/"])

    @unittest.expectedFailure  # results go into innerHTML unescaped: a scraped title can run script
    def test_search_shows_outside_text_as_text(self):
        self.assertNotIn("<img", self.search("zebra", [record(title="zebra <img src=x onerror=alert(1)>")]))

    @unittest.expectedFailure  # RSS wants "Tue, 03 Feb 2026 12:00:00 GMT"; the feed has an ISO date
    def test_feed_dates_are_rss_dates(self):
        item = ET.fromstring(build.build_feed(self.topics, [record()]).encode()).find("channel/item")
        self.assertEqual(parsedate_to_datetime(item.findtext("pubDate")).date().isoformat(), "2026-02-03")


if __name__ == "__main__":
    unittest.main()
