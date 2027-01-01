"""Offline checks of tools/ocr_enrich.py: which records it takes, what it writes, and that it only ever writes to ocr_text/.
PyMuPDF and Tesseract are stubbed; an expectedFailure is a known bug: remove the mark with the fix."""
import contextlib
import io
import json
import os
import subprocess
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

from helper import read, record, temp_dir  # first: it puts tools/ on the import path
import ocr_enrich


class Pdf:
    """The part of a PyMuPDF document the script uses, with its rule that a closed document has no length."""

    def __init__(self, *pages):
        self.pages, self.closed = pages, False

    def __len__(self):
        if self.closed:
            raise ValueError("document closed")
        return len(self.pages)

    def __getitem__(self, key):
        wrap = lambda text: SimpleNamespace(get_text=lambda: text, get_pixmap=lambda dpi: SimpleNamespace(save=lambda path: None))
        return [wrap(t) for t in self.pages[key]] if isinstance(key, slice) else wrap(self.pages[key])

    def close(self):
        self.closed = True


class Ocr(unittest.TestCase):
    def setUp(self):
        self.out, self.rec = temp_dir(self), temp_dir(self)
        for name, value in (("OUT", self.out), ("REC", self.rec)):
            patch = mock.patch.object(ocr_enrich, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.rid = f"test-{uuid.uuid4().hex}"  # the script's temp file is /tmp/ocr_<id>

    def process(self, body, ctype="text/html", pdf=()):
        def download(url, dest):
            with open(dest, "wb") as f:
                f.write(body)
            return ctype
        fitz = SimpleNamespace(open=lambda path: Pdf(*pdf))
        scan = subprocess.CompletedProcess([], 0, stdout="scanned words\n")
        with mock.patch.object(ocr_enrich, "download", side_effect=download) as self.download, \
                mock.patch.dict("sys.modules", fitz=fitz), mock.patch.object(subprocess, "run", return_value=scan):
            meta = ocr_enrich.process(record(self.rid))
        self.assertFalse(os.path.exists(f"/tmp/ocr_{self.rid}"), "temp file left behind")
        self.assertEqual(json.loads(read(self.out, self.rid + ".meta.json")), meta)
        return meta

    def text(self):
        return read(self.out, self.rid + ".txt")

    def test_all_takes_records_without_a_tldr_and_ids_take_exactly_those(self):
        for r in (record("done", tldr="Short."), record("todo"), record("other")):
            with open(os.path.join(self.rec, r["id"] + ".json"), "w") as f:
                json.dump(r, f)
        self.assertEqual([r["id"] for r in ocr_enrich.load_records("all")], ["other", "todo"])
        self.assertEqual([r["id"] for r in ocr_enrich.load_records({"done", "no-such-id"})], ["done"])

    def test_web_page_is_saved_as_plain_text(self):
        meta = self.process(b"<style>p{}</style><script>\nvar x;\n</script><p>Smith &amp; <b>Jones</b></p>\n<p>1975</p>")
        self.assertEqual(self.text(), "Smith & Jones 1975")
        self.assertEqual((meta["status"], meta["chars"]), ("html_text", 18))

    def test_pdf_with_text_is_read_whatever_the_server_calls_it(self):
        for ctype in ("application/pdf", "application/octet-stream"):
            with self.subTest(ctype=ctype):
                meta = self.process(b"%PDF-1.7", ctype, pdf=("word " * 60, "", "last page"))
                self.assertEqual(meta["status"], "digital_text")
                self.assertTrue(self.text().endswith("word\n\nlast page"))

    def test_pdf_in_the_repo_is_used_instead_of_the_download(self):
        os.mkdir(os.path.join(self.out, "source_pdfs"))
        kept = os.path.join(self.out, "source_pdfs", self.rid + ".pdf")
        with open(kept, "wb") as f:
            f.write(b"%PDF-1.7")
        meta = self.process(b"<p>blocked</p>", pdf=("word " * 60,))
        self.download.assert_not_called()
        self.assertEqual(meta["status"], "digital_text")
        self.assertIn("repo-local", meta["note"])
        self.assertTrue(os.path.exists(kept))

    def test_failed_download_is_recorded_and_writes_no_text(self):
        with mock.patch.object(ocr_enrich, "download", side_effect=OSError("410 Gone")):
            meta = ocr_enrich.process(record(self.rid))
        self.assertEqual((meta["status"], meta["error"]), ("fetch_failed", "OSError: 410 Gone"))
        self.assertEqual(os.listdir(self.out), [self.rid + ".meta.json"])

    def test_record_without_a_source_is_not_fetched(self):
        with mock.patch.object(ocr_enrich, "download") as download:
            self.assertEqual(ocr_enrich.process(record(self.rid, sources=[]))["status"], "no_source")
        download.assert_not_called()

    def test_run_reports_each_failure_and_leaves_the_records_alone(self):
        path = os.path.join(self.rec, self.rid + ".json")
        with open(path, "w") as f:
            json.dump(record(self.rid), f)
        before, out = read(path), io.StringIO()
        with mock.patch.object(ocr_enrich, "download", side_effect=OSError("down")), \
                mock.patch("sys.argv", ["ocr_enrich.py"]), contextlib.redirect_stdout(out):
            ocr_enrich.main()
        self.assertIn("done: 0 extracted, 1 failed", out.getvalue())
        self.assertIn(f"FAIL {self.rid}: fetch_failed OSError: down", out.getvalue())
        self.assertEqual(read(path), before)

    @unittest.expectedFailure  # ocr_pdf closes the document, then asks for its length
    def test_scanned_pdf_is_ocrd(self):
        meta = self.process(b"%PDF-1.7", "application/pdf", pdf=("", ""))
        self.assertEqual((meta["status"], meta.get("pages_total"), meta.get("pages_ocrd")), ("ocrd", 2, 2))

    @unittest.expectedFailure  # a bot wall counts as extracted text
    def test_bot_wall_is_not_document_text(self):
        meta = self.process(b"<title>Client Challenge</title><p>JavaScript is disabled in your browser.</p>")
        self.assertNotIn(meta["status"], ("html_text", "digital_text", "ocrd"))

    @unittest.expectedFailure  # so does a page with no text at all
    def test_empty_page_is_not_document_text(self):
        self.assertNotIn(self.process(b"<html></html>")["status"], ("html_text", "digital_text", "ocrd"))


if __name__ == "__main__":
    unittest.main()
