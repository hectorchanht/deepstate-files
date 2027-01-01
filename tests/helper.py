"""Shared set-up for every test file: import paths and the builders, parsers and runners they have in common."""
import contextlib
import html.parser
import io
import os
import sys
import tempfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
import build  # noqa: E402


class Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs.append(dict(attrs).get("href", ""))


def links(page):
    parser = Links()
    parser.feed(page)
    return parser.hrefs


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


def temp_dir(case):
    """A folder that goes away with the test."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return tmp.name


def build_into(dist):
    with mock.patch.object(build, "DIST", dist), contextlib.redirect_stdout(io.StringIO()):
        build.main()


def record(rid="r1", **fields):
    """A valid record; name only the fields the test is about."""
    return {"id": rid, "topic": "epstein", "title": "A title", "date": "2026-02-03", "kind": "document", "status": "verified",
            "summary": "A summary", "sources": [{"label": "Source", "url": "https://a.test/doc"}], "tags": [], "reviewed": True, **fields}
