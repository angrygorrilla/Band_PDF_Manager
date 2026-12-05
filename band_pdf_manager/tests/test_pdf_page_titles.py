"""Tests for the score-splitting logic. OCR is not run: page text is given directly.

Run from band_pdf_manager/:  python -m unittest discover -s tests -p "test_*.py"
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

from PyPDF2 import PdfReader, PdfWriter  # noqa: E402

import pdf_page_titles as ppt  # noqa: E402


class InstrumentsInTextTest(unittest.TestCase):
    def test_longest_name_wins(self):
        self.assertEqual(ppt.instruments_in_text("French Horn in F"), ["french horn"])
        self.assertEqual(ppt.instruments_in_text("Bass Clarinet in Bb"), ["bass clarinet"])
        self.assertEqual(ppt.instruments_in_text("Contrabass Clarinet"), ["contrabass clarinet"])
        self.assertEqual(ppt.instruments_in_text("Piccolo Trumpet"), ["piccolo trumpet"])
        self.assertEqual(ppt.instruments_in_text("Bass Trombone"), ["bass trombone"])

    def test_name_inside_another_word_is_ignored(self):
        self.assertEqual(ppt.instruments_in_text("Flugelhorn"), ["flugelhorn"])
        self.assertEqual(ppt.instruments_in_text("Contrabassoon"), ["contrabassoon"])

    def test_part_numbers_and_plurals_still_match(self):
        self.assertEqual(ppt.instruments_in_text("Trumpet in Bb 1"), ["trumpet"])
        self.assertEqual(ppt.instruments_in_text("Horn2"), ["horn"])
        self.assertEqual(ppt.instruments_in_text("TUBAS"), ["tuba"])

    def test_two_separate_instruments(self):
        self.assertEqual(ppt.instruments_in_text("Flute / Oboe"), ["flute", "oboe"])

    def test_no_instrument(self):
        self.assertEqual(ppt.instruments_in_text("Allegro molto"), [])


class TextToInstrumentTest(unittest.TestCase):
    def test_name_in_header_and_footer_counts_once(self):
        pages = [["Trumpet in Bb 1", "Allegro", "Trumpet in Bb 1 - 2"]]
        self.assertEqual(ppt.text_to_instrument(pages), [["trumpet"]])

    def test_pages_kept_in_order(self):
        pages = [["French Horn"], [], ["Tuba", "Euphonium"]]
        self.assertEqual(ppt.text_to_instrument(pages), [["french horn"], [], ["tuba", "euphonium"]])


class AssignInstrumentsTest(unittest.TestCase):
    def test_unlabelled_and_ambiguous_pages_continue_previous_part(self):
        refs = [["tuba"], [], ["tuba", "euphonium"], ["euphonium"]]
        self.assertEqual(ppt.assign_instruments(refs), ["tuba", "tuba", "tuba", "euphonium"])

    def test_header_and_footer_page_is_not_ambiguous(self):
        refs = ppt.text_to_instrument([["French Horn"], ["French Horn 2", "French Horn - 2"]])
        self.assertEqual(ppt.assign_instruments(refs), ["french horn", "french horn"])


class PagesToSlicesTest(unittest.TestCase):
    def test_every_page_included(self):
        instruments, pages = ppt.instrument_pages_to_slices(["tuba", "tuba", "euphonium"])
        self.assertEqual(instruments, ["tuba", "euphonium"])
        self.assertEqual(pages, [[0, 1], [2]])

    def test_non_contiguous_pages_do_not_pull_in_others(self):
        instruments, pages = ppt.instrument_pages_to_slices(["tuba", "horn", "tuba"])
        self.assertEqual(dict(zip(instruments, pages)), {"tuba": [0, 2], "horn": [1]})


def make_pdf(path, n_pages):
    """Write a PDF whose page i is (100 + i) points wide, so pages can be told apart."""
    writer = PdfWriter()
    for i in range(n_pages):
        writer.add_blank_page(width=100 + i, height=100)
    with open(path, "wb") as f:
        writer.write(f)


def page_ids(path):
    return [int(p.mediabox.width) - 100 for p in PdfReader(path).pages]


class SplitterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.pdf = os.path.join(self.dir, "score.pdf")
        make_pdf(self.pdf, 4)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_each_part_gets_exactly_its_pages(self):
        out = os.path.join(self.dir, "parts")
        written = ppt.pdf_splitter([[0, 1, 3], [2]], ["tuba", "euphonium"], self.pdf, out)
        self.assertEqual([os.path.basename(p) for p in written], ["score_tuba.pdf", "score_euphonium.pdf"])
        self.assertEqual(page_ids(written[0]), [0, 1, 3])
        self.assertEqual(page_ids(written[1]), [2])

    def test_end_to_end_reads_every_page(self):
        page_text = [["Tuba"], [], ["Euphonium"], ["Euphonium - 2"]]
        with mock.patch.object(ppt, "image_to_text", side_effect=page_text) as ocr:
            written = ppt.end_to_end_pdf(self.pdf, os.path.join(self.dir, "parts"))
        self.assertEqual(ocr.call_count, 4)
        self.assertEqual([page_ids(p) for p in written], [[0, 1], [2, 3]])

    def test_max_pages_limits_ocr(self):
        with mock.patch.object(ppt, "image_to_text", return_value=["Tuba"]) as ocr:
            self.assertEqual(ppt.pdf_to_instruments(self.pdf, max_pages=2), ["tuba", "tuba"])
        self.assertEqual(ocr.call_count, 2)


class ReaderTest(unittest.TestCase):
    def test_ocr_reader_created_once(self):
        fake_easyocr = mock.MagicMock()
        fake_easyocr.Reader.return_value.readtext.return_value = ["Tuba"]
        with mock.patch.dict(sys.modules, {"easyocr": fake_easyocr}), mock.patch.object(ppt, "_reader", None):
            ppt.image_to_text("img1")
            ppt.image_to_text("img2")
        fake_easyocr.Reader.assert_called_once_with(["en"])


if __name__ == "__main__":
    unittest.main()
