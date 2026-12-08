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

    def test_singular_and_plural_both_match(self):
        for text, instrument in [("Cymbal", "cymbals"), ("Suspended Cymbal", "cymbals"), ("Crash Cymbals", "cymbals"),
                                 ("Mallet Percussion", "mallets"), ("Mallets", "mallets"),
                                 ("Bell", "bells"), ("Chime", "chimes"),
                                 ("Bass", "bass"), ("Basses", "bass"), ("String Bass", "bass"),
                                 ("Bass Drum", "bass drum"), ("Bass Drums", "bass drum"),
                                 ("Electric Bass", "electric bass"), ("Electric Basses", "electric bass")]:
            self.assertEqual(ppt.instruments_in_text(text), [instrument], text)

    def test_bass_does_not_take_other_instruments(self):
        for text, instrument in [("Bass Clarinets", "bass clarinet"), ("Double Bass", "double bass"),
                                 ("Bassoons", "bassoon"), ("Contrabass Clarinet", "contrabass clarinet")]:
            self.assertEqual(ppt.instruments_in_text(text), [instrument], text)

    def test_optional_does_not_get_in_the_way(self):
        for text, instrument in [("Electric Bass (optional)", "electric bass"), ("Optional Electric Bass", "electric bass"),
                                 ("Opt. Bass", "bass"), ("Bass (opt)", "bass"), ("Bass Drum (optional)", "bass drum"),
                                 ("Crash Cymbals (opt.)", "cymbals"), ("Mallet Percussion (optional)", "mallets")]:
            self.assertEqual(ppt.instruments_in_text(text), [instrument], text)

    def test_two_separate_instruments(self):
        self.assertEqual(ppt.instruments_in_text("Flute / Oboe"), ["flute", "oboe"])
        self.assertEqual(ppt.instruments_in_text("Bass Drum & Cymbals"), ["bass drum", "cymbals"])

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


def use_easyocr(test):
    """Read pages with EasyOCR (faked in these tests), the alternate route; Google Cloud Vision is the default."""
    patcher = mock.patch.dict(os.environ, {"BPM_OCR": "easyocr"})
    patcher.start()
    test.addCleanup(patcher.stop)


class SplitterTest(unittest.TestCase):
    def setUp(self):
        use_easyocr(self)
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


class PartNumberTest(unittest.TestCase):
    def test_number_after_name_and_key(self):
        cases = {"Trumpet in Bb 2": "2", "TRUMPET IN B♭ 3": "3", "Horn2": "2", "Trumpets 1": "1",
                 "Trombone II": "2", "Clarinet in Bb IV": "4", "Bb Clarinet 01": "1"}
        for text, number in cases.items():
            instrument = ppt.instruments_in_text(text)[0]
            self.assertEqual(ppt.part_number(instrument, [text]), number, text)
        self.assertEqual(ppt.part_number("french horn", ["French Horn in F 1"]), "1")

    def test_number_after_a_plural_or_singular_name(self):
        cases = {"Basses 2": "2", "Mallet 2": "2", "Mallets II": "2", "Cymbal 1": "1", "Electric Bass 2": "2"}
        for text, number in cases.items():
            instrument = ppt.instruments_in_text(text)[0]
            self.assertEqual(ppt.part_number(instrument, [text]), number, text)

    def test_number_after_optional(self):
        cases = {"Electric Bass (optional) 1": "1", "Bass opt. 2": "2", "Mallets [Opt] 3": "3", "Opt. Bass 2": "2"}
        for text, number in cases.items():
            instrument = ppt.instruments_in_text(text)[0]
            self.assertEqual(ppt.part_number(instrument, [text]), number, text)
        self.assertIsNone(ppt.part_number("electric bass", ["Electric Bass (optional)"]))

    def test_page_number_after_a_dash_is_not_a_part_number(self):
        self.assertEqual(ppt.part_number("trumpet", ["Trumpet in Bb 1 - 2"]), "1")
        self.assertIsNone(ppt.part_number("tuba", ["Tuba - 2"]))

    def test_no_number(self):
        for text in ["Tuba", "Flute in C", "Clarinet 2019", "Horn 0", "Trumpet in"]:
            self.assertIsNone(ppt.part_number(ppt.instruments_in_text(text)[0], [text]), text)

    def test_looks_at_every_line_on_the_page(self):
        self.assertEqual(ppt.part_number("trumpet", ["Trumpet", "Allegro", "Trumpet in Bb 2"]), "2")

    def test_bass_clef_read_as_9_is_not_a_part_number(self):
        self.assertIsNone(ppt.part_number("tuba", ["Tuba 9"]))
        self.assertIsNone(ppt.part_number("trombone", ["Trombone 9:"]))
        self.assertEqual(ppt.part_number("trombone", ["3rd Trombone 9:"]), "3")

    def test_9_is_a_part_number_after_8_parts(self):
        self.assertIsNone(ppt.part_number("trombone", ["Trombone 9:"], parts_before=7))
        self.assertEqual(ppt.part_number("trombone", ["Trombone 9:"], parts_before=8), "9")
        self.assertEqual(ppt.part_number("horn", ["Horn 8 & 9"], parts_before=7), "8")
        self.assertEqual(ppt.part_number("horn", ["Horn 8 & 9"], parts_before=8), "8 & 9")

    def test_number_before_the_name(self):
        cases = {"1st Bb CLARINET": "1", "2nd Bb Clarinet.": "2", "3rd Trombone": "3", "4th Horn": "4",
                 "2d Bb CLARINET": "2", "3d TROMBONE": "3", "Ist Bb Cornet": "1", "lst Cornet": "1",
                 "1st. Cornet": "1", "Second Cornet": "2", "SOLO Bb CLARINET": "Solo", "Solo or1 Bb Clarinet": "Solo",
                 "Solo or 1st Cornet": "Solo", "1st Eb Alto Saxophone": "1"}
        for text, number in cases.items():
            instrument = ppt.instruments_in_text(text)[0]
            self.assertEqual(ppt.part_number(instrument, [text]), number, text)

    def test_shared_parts(self):
        self.assertEqual(ppt.part_number("trombone", ["1st & 2d TROMBONES"]), "1 & 2")
        self.assertEqual(ppt.part_number("cornet", ["2nd & 3rd Bb CORNETS."]), "2 & 3")
        self.assertEqual(ppt.part_number("horn", ["Horn in F 3 & 4"]), "3 & 4")
        self.assertEqual(ppt.part_number("horn", ["Horn 1 and 2"]), "1 & 2")

    def test_numbers_inside_words_or_far_from_the_name_do_not_count(self):
        self.assertIsNone(ppt.part_number("trombone", ["Waltz 1st movement - Trombone"]))
        self.assertIsNone(ppt.part_number("cornet", ["21st Cornet"]))

    def test_eb_clarinet_and_cornet_are_their_own_instruments(self):
        self.assertEqual(ppt.instruments_in_text("Eb CLARINET."), ["eb clarinet"])
        self.assertEqual(ppt.instruments_in_text("Eb CORNET"), ["eb cornet"])
        self.assertEqual(ppt.instruments_in_text("1st Bb Clarinet"), ["clarinet"])


class ConductorPageTest(unittest.TestCase):
    def test_says_conductor_or_score(self):
        for page in [["CONDUCTOR", "(Bb Cornet)"], ["1st Bb Cornet", "(Conductor)"], ["Full Score"],
                     ["Condensed Score", "Allegro"]]:
            self.assertTrue(ppt.is_conductor_page(page), page)

    def test_full_score_staff_labels(self):
        # what OCR read down the side of a full-score page
        page = ["FI.", "Cl. 1-2", "A. Sx. 1-2", "T. Sx.", "Tpt. 1-2", "Mell.", "Tuba 9", "B. Dr.", "Cym."]
        self.assertTrue(ppt.is_conductor_page(page))

    def test_a_part_with_tempo_marks_is_not_a_score(self):
        page = ["Bb Trumpet 2", "rall.", "cresc.", "dim.", "rit.", "a tempo", "accel.", "Cl.", "Fl."]
        self.assertFalse(ppt.is_conductor_page(page))
        self.assertFalse(ppt.is_conductor_page(["Tuba", "Allegro"]))
        self.assertFalse(ppt.is_conductor_page([]))


class ReadPagesTest(unittest.TestCase):
    def setUp(self):
        use_easyocr(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.pdf = os.path.join(self.dir, "score.pdf")
        make_pdf(self.pdf, 3)

    def test_returns_text_per_page_and_saves_page_images(self):
        pages_dir = os.path.join(self.dir, "pages")
        with mock.patch.object(ppt, "image_to_text", side_effect=[["Tuba"], [], ["Horn"]]):
            self.assertEqual(ppt.read_pages(self.pdf, pages_dir), [["Tuba"], [], ["Horn"]])
        self.assertEqual(sorted(os.listdir(pages_dir)), ["1.png", "2.png", "3.png"])
        import fitz
        # page 3 is 102 points wide; at 1x zoom that is 102 pixels
        self.assertEqual(fitz.Pixmap(os.path.join(pages_dir, "3.png")).width, 102)

    def test_without_pages_dir_saves_nothing(self):
        with mock.patch.object(ppt, "image_to_text", return_value=[]):
            ppt.read_pages(self.pdf)
        self.assertEqual(os.listdir(self.dir), ["score.pdf"])


class ProposeSplitTest(unittest.TestCase):
    def test_runs_of_one_instrument_become_segments(self):
        proposal = ppt.propose_split([["Flute"], [], ["Clarinet in Bb"], ["Clarinet - 2"], ["French Horn in F"]])
        self.assertEqual(proposal["page_count"], 5)
        self.assertEqual(proposal["segments"], [
            {"name": "Flute", "first": 1, "last": 2, "skip": False},
            {"name": "Clarinet", "first": 3, "last": 4, "skip": False},
            {"name": "French Horn", "first": 5, "last": 5, "skip": False},
        ])

    def test_leading_unlabelled_pages_are_skipped(self):
        segments = ppt.propose_split([["Hands of Mercy"], ["Program note"], ["Tuba"]])["segments"]
        self.assertEqual(segments[0], {"name": "Unlabelled pages", "first": 1, "last": 2, "skip": True})
        self.assertEqual(segments[1]["name"], "Tuba")

    def test_instrument_that_comes_back_gets_two_segments(self):
        segments = ppt.propose_split([["Tuba"], ["Horn"], ["Tuba"]])["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments],
                         [("Tuba", 1, 1), ("Horn", 2, 2), ("Tuba", 3, 3)])

    def test_segments_cover_every_page_once(self):
        page_text = [[], ["Tuba"], ["Tuba", "Euphonium"], [], ["Euphonium"], ["Flute"], []]
        segments = ppt.propose_split(page_text)["segments"]
        pages = [p for s in segments for p in range(s["first"], s["last"] + 1)]
        self.assertEqual(pages, list(range(1, 8)))

    def test_part_numbers_start_new_parts(self):
        page_text = [["Trumpet in Bb 1"], ["Trumpet in Bb 1 - 2"], ["Trumpet in Bb 2"], [], ["Trumpet in Bb 3"],
                     ["Tuba"]]
        segments = ppt.propose_split(page_text)["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments],
                         [("Trumpet 1", 1, 2), ("Trumpet 2", 3, 4), ("Trumpet 3", 5, 5), ("Tuba", 6, 6)])

    def test_conductor_and_full_score_pages_become_conductor(self):
        score_page = ["Fl.", "Cl. 1-2", "A. Sx.", "Tpt. 1-2", "Tuba 9", "B. Dr."]
        page_text = [["Cover"], ["CONDUCTOR", "(Bb Cornet)"], score_page, ["mf"], ["1st Bb Cornet"], ["2d Bb Cornet"]]
        proposal = ppt.propose_split(page_text)
        self.assertEqual([(s["name"], s["first"], s["last"], s["skip"]) for s in proposal["segments"]], [
            ("Unlabelled pages", 1, 1, True), ("Conductor", 2, 4, False), ("Cornet 1", 5, 5, False),
            ("Cornet 2", 6, 6, False)])
        self.assertEqual(proposal["ocr_text_per_page"][1], ["CONDUCTOR", "(Bb Cornet)"])

    def test_numbers_before_names_split_old_style_parts(self):
        page_text = [["SOLO Bb CLARINET"], ["1st Bb CLARINET"], ["2d Bb CLARINET"], ["3d Bb CLARINET"], [],
                     ["1st & 2d TROMBONES"], ["3rd Trombone 9:"]]
        segments = ppt.propose_split(page_text)["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments], [
            ("Clarinet Solo", 1, 1), ("Clarinet 1", 2, 2), ("Clarinet 2", 3, 3), ("Clarinet 3", 4, 5),
            ("Trombone 1 & 2", 6, 6), ("Trombone 3", 7, 7)])

    def test_ninth_part_after_eight_numbered_parts(self):
        eight = [[f"Trombone {n}"] for n in range(1, 9)]
        segments = ppt.propose_split(eight + [["Trombone 9:"]])["segments"]
        self.assertEqual(segments[-1]["name"], "Trombone 9")
        # with only 7 before it, the 9 is the clef and the page carries on with Trombone 7
        segments = ppt.propose_split(eight[:7] + [["Trombone 9:"]])["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments][-1], ("Trombone 7", 7, 8))
        # other instruments' parts don't count
        segments = ppt.propose_split([[f"Horn {n}"] for n in range(1, 9)] + [["Tuba 9"]])["segments"]
        self.assertEqual(segments[-1]["name"], "Tuba")

    def test_ninth_part_rule_works_for_every_instrument(self):
        import helpers
        for instrument in helpers.all_instruments:
            name = instrument.title()
            eight = [[f"{name} {n}"] for n in range(1, 9)]
            with self.subTest(instrument):
                self.assertEqual(ppt.propose_split(eight + [[f"{name} 9:"]])["segments"][-1]["name"], f"{name} 9")
                self.assertEqual(ppt.propose_split(eight[:7] + [[f"{name} 9:"]])["segments"][-1]["name"], f"{name} 7")
                self.assertEqual(ppt.propose_split([[f"{name} 9"]])["segments"][-1]["name"], name)

    def test_first_part_without_a_number_is_numbered_when_others_are(self):
        # first trumpet part headed just "Bb Trumpet", the second "Bb Trumpet 2"
        page_text = [["Bb Trumpet"], ["Bb Trumpet 2"], ["Tuba"], ["Bb Trumpet"]]
        segments = ppt.propose_split(page_text)["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments],
                         [("Trumpet 1", 1, 1), ("Trumpet 2", 2, 2), ("Tuba", 3, 3), ("Trumpet 1", 4, 4)])

    def test_unlabelled_pages_are_not_numbered(self):
        segments = ppt.propose_split([["Allegro"], ["Tuba"]])["segments"]
        self.assertEqual([s["name"] for s in segments], ["Unlabelled pages", "Tuba"])

    def test_page_without_a_number_continues_the_numbered_part(self):
        segments = ppt.propose_split([["Horn 2"], ["Horn"], ["Horn - 3"]])["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments], [("Horn 2", 1, 3)])

    def test_number_on_a_page_naming_two_instruments_is_ignored(self):
        segments = ppt.propose_split([["Flute"], ["Oboe 2", "Flute 1"]])["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments], [("Flute", 1, 2)])

    def test_keeps_the_text_that_named_an_instrument(self):
        proposal = ppt.propose_split([["Trumpet in Bb 1", "Allegro", "Trumpet in Bb 1"], ["mf"], []])
        self.assertEqual(proposal["ocr_text_per_page"], [["Trumpet in Bb 1"], [], []])

    def test_empty_score(self):
        self.assertEqual(ppt.propose_split([]), {"page_count": 0, "segments": [], "ocr_text_per_page": []})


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
