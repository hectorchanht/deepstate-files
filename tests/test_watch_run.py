"""Offline checks of a whole watcher run: what it polls, what it files, and what it survives.
An expectedFailure is a known bug: remove the mark with the fix."""
import contextlib
import io
import json
import os
import unittest
from datetime import date
from unittest import mock

from helper import read, temp_dir  # first: it puts tools/ on the import path
import watch

NARA = "https://www.archives.gov/news"
VAULT = "https://vault.fbi.gov/recently-added"


class WatcherRun(unittest.TestCase):
    def setUp(self):
        self.rec = temp_dir(self)
        patch = mock.patch.object(watch, "REC", self.rec)
        patch.start()
        self.addCleanup(patch.stop)

    def run_watcher(self, pages=None, doj=()):
        """One run over stubbed sources; a source not named in `pages` is down. Returns the filed records."""
        pages = {watch.DOJ_API: json.dumps({"results": list(doj)}), **(pages or {})}
        self.polled = []

        def fetch(url):
            self.polled.append(url)
            if url not in pages:
                raise OSError("down")
            return pages[url]
        with mock.patch.object(watch, "fetch", side_effect=fetch), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            watch.main()
        return [json.loads(read(self.rec, name)) for name in sorted(os.listdir(self.rec))]

    def test_every_source_is_polled_and_a_dead_one_costs_only_itself(self):
        filed = self.run_watcher({NARA: '<a href="/news/jfk-records">New JFK records released</a>'})
        self.assertEqual(self.polled, [watch.DOJ_API, VAULT, NARA, "https://oversight.house.gov/release"])
        self.assertEqual([r["sources"][0]["url"] for r in filed], ["https://www.archives.gov/news/jfk-records"])

    def test_second_run_files_nothing_new(self):
        pages = {NARA: '<a href="/news/jfk-records">New JFK records released</a>'}
        first = self.run_watcher(pages)
        self.assertEqual(len(first), 1)
        # A new headline on a release already filed must not file it again.
        self.assertEqual(self.run_watcher({NARA: '<a href="/news/jfk-records/">Updated: JFK records page</a>'}), first)

    def test_an_unreadable_record_does_not_stop_the_run(self):
        with open(os.path.join(self.rec, "broken.json"), "w") as f:
            f.write("{")
        self.assertEqual(watch.known_urls(), set())

    def test_links_that_are_not_pages_are_skipped_and_one_page_is_capped(self):
        page = '<a href="mailto:foia@a.test">Email the FOIA office</a><a href="#foia">Jump to the FOIA part</a>' + "".join(
            f'<a href="/r/{i}?a=1&amp;b=2">Epstein release number {i}</a>' for i in range(30))
        with mock.patch.object(watch, "fetch", return_value=page):
            found = watch.scrape_links("https://a.test/news", "https://a.test/", set())
        self.assertEqual([f["url"] for f in found], [f"https://a.test/r/{i}?a=1&b=2" for i in range(25)])

    @unittest.expectedFailure  # the API sends epoch seconds; the first 10 characters are kept as the date
    def test_doj_date_is_a_date(self):
        filed = self.run_watcher(doj=[{"title": "Epstein records", "url": "/opa/pr/1", "date": "1770076800"}])
        self.assertRegex(filed[0]["date"], r"^\d{4}-\d\d-\d\d$")
        date.fromisoformat(filed[0]["date"])

    @unittest.expectedFailure  # the file name is the first 60 characters of the title, and the second release is dropped
    def test_two_releases_with_the_same_long_opening_are_both_filed(self):
        title = "Task Force on the Declassification of Federal Secrets announces hearing on "
        filed = self.run_watcher(doj=[{"title": title + end, "url": f"/opa/pr/{end}", "date": "2026-02-03"} for end in ("jfk", "rfk")])
        self.assertEqual(len(filed), 2)

    @unittest.expectedFailure  # "vault" matches the host name of every link on vault.fbi.gov
    def test_site_menu_is_not_filed(self):
        self.assertEqual(self.run_watcher({VAULT: '<a href="https://vault.fbi.gov/about-us">About this website</a>'}), [])

    @unittest.expectedFailure  # one item without a title raises before the other sources are polled
    def test_one_bad_doj_item_does_not_stop_the_run(self):
        try:
            self.run_watcher(doj=[{"title": None, "url": "/opa/pr/1", "date": "2026-02-03"}])
        except AttributeError:
            pass
        self.assertIn(NARA, self.polled)


if __name__ == "__main__":
    unittest.main()
