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

import part_names  # noqa: E402
import pdf_page_titles as ppt  # noqa: E402


class InstrumentsInTextTest(unittest.TestCase):
    def test_longest_name_wins(self):
        self.assertEqual(ppt.instruments_in_text("French Horn in F"), ["horn"])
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
        self.assertEqual(ppt.text_to_instrument(pages), [["horn"], [], ["tuba", "euphonium"]])


class AssignInstrumentsTest(unittest.TestCase):
    def test_unlabelled_and_ambiguous_pages_continue_previous_part(self):
        refs = [["tuba"], [], ["tuba", "euphonium"], ["euphonium"]]
        self.assertEqual(ppt.assign_instruments(refs), ["tuba", "tuba", "tuba", "euphonium"])

    def test_header_and_footer_page_is_not_ambiguous(self):
        refs = ppt.text_to_instrument([["French Horn"], ["French Horn 2", "French Horn - 2"]])
        self.assertEqual(ppt.assign_instruments(refs), ["horn", "horn"])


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

    def test_eb_clarinet_and_cornet_are_clarinets_and_cornets_in_another_key(self):
        self.assertEqual(ppt.instruments_in_text("Eb CLARINET."), ["clarinet"])
        self.assertEqual(ppt.instruments_in_text("Eb CORNET"), ["cornet"])
        self.assertEqual(ppt.instruments_in_text("1st Bb Clarinet"), ["clarinet"])
        segments = ppt.propose_split([["Eb CLARINET."], ["1st Bb Clarinet"], ["2nd Bb Clarinet"]])["segments"]
        self.assertEqual([s["name"] for s in segments], ["Clarinet in E♭", "Clarinet in B♭ 1", "Clarinet in B♭ 2"])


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
            {"name": "Horn", "first": 5, "last": 5, "skip": False},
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
        import part_names
        for instrument in part_names.INSTRUMENTS:
            name = instrument.name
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


def names(page_text):
    return [(s["name"], s["first"], s["last"]) for s in ppt.propose_split(page_text)["segments"]]


class FamiliesAndTypesTest(unittest.TestCase):
    def test_bass_clarinet_is_not_a_clarinet(self):
        self.assertEqual(names([["Clarinet in Bb 1"], ["Clarinet in Bb 2"], ["Bass Clarinet in Bb"]]),
                         [("Clarinet 1", 1, 1), ("Clarinet 2", 2, 2), ("Bass Clarinet", 3, 3)])
        self.assertEqual(names([["Bass Clarinet"], ["Clarinet"]]), [("Bass Clarinet", 1, 1), ("Clarinet", 2, 2)])

    def test_types_of_a_family(self):
        for text, name in [("Eb Alto Saxophone", "Alto Saxophone"), ("Bari Sax", "Baritone Saxophone"),
                           ("Alto Clarinet", "Alto Clarinet"), ("Contra-Alto Clarinet", "Contra-Alto Clarinet"),
                           ("Bass Trombone", "Bass Trombone"), ("Alto Flute", "Alto Flute"),
                           ("Piccolo Trumpet", "Piccolo Trumpet"), ("Contrabassoon", "Contrabassoon")]:
            self.assertEqual(names([[text]]), [(name, 1, 1)], text)

    def test_a_type_split_over_two_lines(self):
        self.assertEqual(names([["Home Page", "E> Alto", "Saxophone"]]), [("Alto Saxophone", 1, 1)])

    def test_baritone_and_timpani_are_instruments(self):
        self.assertEqual(names([["BARITONE 9:"], ["TYMPANI in F & C", "or Drums ad lib."], ["BASS DRUM"]]),
                         [("Baritone", 1, 1), ("Timpani", 2, 2), ("Bass Drum", 3, 3)])


class KeysTest(unittest.TestCase):
    def test_horn_in_f_and_horn_in_e_flat_are_different_parts(self):
        segments = ppt.propose_split([["Horn in F 1"], ["Horn in F 2"], ["Horn in Eb"], ["Horn - 2"]])["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments],
                         [("Horn in F 1", 1, 1), ("Horn in F 2", 2, 2), ("Horn in E♭", 3, 4)])
        import splits
        self.assertEqual(splits.instrument_folders([s["name"] for s in segments]), ["Horn", "Horn", "Horn"])

    def test_keys_as_ocr_reads_them(self):
        for text in ["Horn in Eb", "Horn in E♭", "Horn in E flat", "HORN IN E-FLAT", "Eb Horn", "E> Horn"]:
            self.assertEqual(names([["Horn in F"], [text]])[1][0], "Horn in E♭", text)

    def test_the_usual_key_is_named_only_beside_another_key(self):
        self.assertEqual(names([["Bb Trumpet 1"], ["B> Trumpet 2"], ["Trumpet in B flat 3"]]),
                         [("Trumpet 1", 1, 1), ("Trumpet 2", 2, 2), ("Trumpet 3", 3, 3)])
        self.assertEqual(names([["Bb Trumpet 1"], ["C Trumpet"]]), [("Trumpet in B♭ 1", 1, 1), ("Trumpet in C", 2, 2)])

    def test_a_lost_flat_is_the_usual_key(self):
        # OCR often drops the flat sign: "Solo B Cornet" is the B♭ cornet
        self.assertEqual(names([["Solo B Cornet"], ["Eb Cornet"]]),
                         [("Cornet in B♭ Solo", 1, 1), ("Cornet in E♭", 2, 2)])

    def test_instruments_without_keys_ignore_them(self):
        self.assertEqual(names([["TYMPANI in F & C"]]), [("Timpani", 1, 1)])


class ClefsTest(unittest.TestCase):
    def test_euphonium_treble_and_bass_clef_are_different_parts(self):
        segments = ppt.propose_split([["Euphonium T.C."], ["Allegro"], ["Euphonium B.C."], ["Euphonium B.C. - 2"]])["segments"]
        self.assertEqual([(s["name"], s["first"], s["last"]) for s in segments],
                         [("Euphonium T.C.", 1, 2), ("Euphonium B.C.", 3, 4)])
        import splits
        self.assertEqual(splits.instrument_folders([s["name"] for s in segments]), ["Euphonium", "Euphonium"])

    def test_clefs_as_ocr_reads_them(self):
        for treble in ["Euphonium (T.C.)", "EUPHONIUM TC", "Euphonium (TC)", "Euphonium Treble Clef",
                       "Euphonium T. C.", "EUPHONIUM &"]:
            self.assertEqual(names([["Euphonium"], [treble]])[1][0].split()[-1], "T.C.", treble)
        for bass in ["Euphonium B.C.", "Euphonium (Bass Clef)", "EUPHONIUM 9:"]:
            self.assertEqual(names([["Euphonium T.C."], [bass]])[1][0], "Euphonium B.C.", bass)

    def test_bass_clef_is_not_the_bass(self):
        self.assertEqual(ppt.instruments_in_text("Euphonium Bass Clef"), ["euphonium"])

    def test_a_part_that_does_not_say_is_in_bass_clef(self):
        self.assertEqual(names([["Euphonium T.C."], ["Euphonium"]]),
                         [("Euphonium T.C.", 1, 1), ("Euphonium B.C.", 2, 2)])

    def test_clef_named_only_where_it_tells_parts_apart(self):
        self.assertEqual(names([["Euphonium B.C."], ["Tuba"]]), [("Euphonium", 1, 1), ("Tuba", 2, 2)])
        self.assertEqual(names([["Horn T.C."]]), [("Horn", 1, 1)])

    def test_numbered_parts_in_two_clefs(self):
        self.assertEqual(names([["Euphonium 1 T.C."], ["Euphonium 2 T.C."], ["Euphonium 1 B.C."]]),
                         [("Euphonium T.C. 1", 1, 1), ("Euphonium T.C. 2", 2, 2), ("Euphonium B.C. 1", 3, 3)])
        self.assertEqual(names([["Euphonium (Treble Clef) 2"], ["Euphonium B.C. 2"]]),
                         [("Euphonium T.C. 2", 1, 1), ("Euphonium B.C. 2", 2, 2)])

    def test_a_treble_clef_sign_before_or_is_and(self):
        self.assertEqual(names([["3d TROMBONE &", "or Bb BASS"]]), [("Trombone 3", 1, 1)])


class PositionTest(unittest.TestCase):
    def line(self, text, left, top):
        return part_names.OcrLine(text, (left, top, left + 0.2, top + 0.02))

    def test_the_part_name_at_the_top_wins_over_cues_lower_down(self):
        page = [self.line("Allegro", 0.4, 0.1), self.line("Oboe", 0.05, 0.05), self.line("Flute cue", 0.3, 0.5),
                self.line("(Clarinet)", 0.6, 0.6)]
        self.assertEqual(names([page]), [("Oboe", 1, 1)])

    def test_top_left_wins_over_top_right(self):
        page = [self.line("Humoreske", 0.4, 0.05), self.line("Tuba", 0.75, 0.08), self.line("Trumpet in Bb 2", 0.05, 0.1)]
        self.assertEqual(names([page]), [("Trumpet 2", 1, 1)])

    def test_cues_in_the_body_of_a_page_do_not_start_a_part(self):
        pages = [[self.line("Flute", 0.05, 0.05)], [self.line("Oboe", 0.5, 0.5), self.line("rit.", 0.5, 0.6)]]
        self.assertEqual(names(pages), [("Flute", 1, 2)])

    def test_a_footer_carries_on_its_part_but_does_not_start_another(self):
        pages = [[self.line("Flute", 0.05, 0.05)], [self.line("Flute - 2", 0.4, 0.95)],
                 [self.line("Oboe - 2", 0.4, 0.95)]]
        self.assertEqual(names(pages), [("Flute", 1, 3)])
        self.assertEqual(names([[self.line("Oboe - 2", 0.4, 0.95)]]), [("Oboe", 1, 1)])

    def test_without_positions_the_first_lines_are_the_header(self):
        # Vision reads from the top of the page down: a cue far down the list gives way to the name at the top
        page = ["Humoreske", "Bb SOPRANO SAXOPHONE", "Anton Dvořák", "f", "Poco lento", "8", "2d Cl. or Alto Sax."]
        self.assertEqual(names([page]), [("Soprano Saxophone", 1, 1)])
        self.assertEqual(names([["Flute"], ["Trio.", "a tempo", "rit.", "Coda.", "cresc.", "Bass"]]), [("Flute", 1, 2)])

    def test_a_heading_wins_over_a_name_in_passing(self):
        page = ["1-210", "Polka", "Solo B Cornet", "Universal Band", "Full Band $1.50 Small Orch. & Piano .75"]
        self.assertEqual(names([page]), [("Cornet Solo", 1, 1)])

    def test_cue_words_give_way(self):
        self.assertEqual(names([["2d Bb CLARINET", "Poco lento", "p", "Altos"]]), [("Clarinet 2", 1, 1)])


RECORDINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vision_recordings")


def recorded_split(score, positions=True):
    """The proposed split of a recorded score: with each line's position on the page as Vision gave it, or with
    the text alone (as EasyOCR gives it), when only reading order tells where a line is."""
    import json
    with open(os.path.join(RECORDINGS, score + ".json"), encoding="utf-8") as f:
        pages = json.load(f)["pages"]
    texts = []
    for page in pages:
        lines = [line.strip() for line in page["text"].split("\n") if line.strip()]
        if positions:
            lines = [part_names.OcrLine(line, box) for line, box in zip(lines, page["boxes"])]
        texts.append(lines)
    return names(texts)


class RecordedScoresTest(unittest.TestCase):
    """The scores whose Vision answers are recorded split the way a librarian would, from where the text is on
    the page and from the text alone."""

    def assertSplit(self, score, expected):
        self.assertEqual(recorded_split(score), expected)
        self.assertEqual(recorded_split(score, positions=False), expected)

    def test_every_recorded_line_has_a_position(self):
        import json
        for score in ["Humoreske_hildreth", "Randy Standy Stand Tunes", "ThreeStarPolka"]:
            with open(os.path.join(RECORDINGS, score + ".json"), encoding="utf-8") as f:
                for page in json.load(f)["pages"]:
                    lines = [line for line in page["text"].split("\n") if line.strip()]
                    self.assertEqual(len(page.get("boxes", [])), len(lines), (score, page["page"]))

    def test_a_full_score_page_with_names_down_the_side(self):
        # the first page of Randy Standy: "Flute" is the top staff, near the top left, but not a part's name
        page = [part_names.OcrLine(text, (0.06, top, 0.1, top + 0.01)) for text, top in [
            ("Score", 0.1), ("Flute", 0.19), ("B> Clarinet 1-2", 0.24), ("E- Alto", 0.28), ("Tuba", 0.58)]]
        self.assertEqual(names([page]), [("Conductor", 1, 1)])

    def test_a_full_score_page_mixing_full_names_and_short_labels(self):
        for page in [["Flute", "Cl. 1-2", "A. Sx.", "Tuba"], ["Oboe", "Cl. 1-2", "Trumpet", "Tbn."]]:
            proposal = ppt.propose_split([["Flute"], page, ["mf"], ["Tuba"]])
            self.assertEqual([(s["name"], s["first"], s["last"]) for s in proposal["segments"]],
                             [("Flute", 1, 1), ("Conductor", 2, 3), ("Tuba", 4, 4)])
            self.assertEqual(proposal["conductor_pages"], [2])

    def test_a_part_with_short_cues_is_not_a_score(self):
        # one name in full, and cues for three others
        self.assertEqual(names([["Bb Trumpet 2", "Fl.", "Cl.", "Tbn."]]), [("Trumpet 2", 1, 1)])
        # a part for two instruments, with a cue at each change: "Fl." and "Flute" are one instrument
        self.assertNotIn("conductor_pages", ppt.propose_split([["Flute", "Piccolo", "Fl.", "Picc."]]))
        # cues in the middle of the page are not staff labels
        def line(text, left, top):
            return part_names.OcrLine(text, (left, top, left + 0.1, top + 0.01))
        page = [line("Flute", 0.06, 0.05), line("Piccolo", 0.06, 0.08), line("Ob.", 0.4, 0.4), line("Cl.", 0.6, 0.6)]
        self.assertNotIn("conductor_pages", ppt.propose_split([page]))

    def test_every_short_label_stands_for_one_instrument(self):
        for label, instrument in ppt._staff_abbreviations.items():
            if instrument != "guitar":  # not in instruments.json yet
                self.assertIn(instrument, part_names.BY_ID, label)

    def test_humoreske(self):
        split = recorded_split("Humoreske_hildreth")
        self.assertEqual(recorded_split("Humoreske_hildreth", positions=False), split)
        self.assertEqual(split, [
            ("Conductor", 1, 1), ("Flute", 2, 2), ("Oboe", 3, 3), ("Bassoon", 4, 4), ("Clarinet in E♭", 5, 5),
            ("Clarinet in B♭ Solo", 6, 6), ("Clarinet in B♭ 1", 7, 7), ("Clarinet in B♭ 2", 8, 8),
            ("Clarinet in B♭ 3", 9, 9), ("Soprano Saxophone", 10, 10), ("Alto Saxophone", 11, 11),
            ("Tenor Saxophone", 12, 12), ("Baritone Saxophone", 13, 13), ("Cornet in E♭", 14, 14),
            ("Cornet in B♭ 1", 15, 15), ("Cornet in B♭ 2 & 3", 16, 16), ("Alto Horn 1", 17, 17),
            ("Alto Horn 2", 18, 18), ("Alto Horn 3 & 4", 19, 19), ("Horn 1", 20, 20), ("Horn 2", 21, 21),
            ("Horn 3 & 4", 22, 22), ("Trombone 1 & 2", 23, 23), ("Trombone 3", 24, 24), ("Trombone 1 & 2", 25, 25),
            ("Trombone 2", 26, 26), ("Baritone T.C.", 27, 27), ("Baritone B.C.", 28, 28), ("Tuba", 29, 29),
            ("Bass Drum", 30, 30), ("Timpani", 31, 31)])
        import splits
        files = splits.split_to_files([{"name": n, "first": a, "last": b, "skip": False} for n, a, b in split])
        folders = dict(zip([n for n, _ in files], splits.instrument_folders([n for n, _ in files])))
        self.assertEqual({n: folders[n] for n in ["Horn 3 & 4", "Trombone 1 & 2", "Trombone 3", "Baritone T.C.",
                                                  "Baritone B.C.", "Clarinet in E♭", "Clarinet in B♭ Solo",
                                                  "Timpani", "Bass Drum"]},
                         {"Horn 3 & 4": "Horn", "Trombone 1 & 2": "Trombone", "Trombone 3": "Trombone",
                          "Baritone T.C.": "Baritone", "Baritone B.C.": "Baritone", "Clarinet in E♭": "Clarinet",
                          "Clarinet in B♭ Solo": "Clarinet", "Timpani": None, "Bass Drum": None})

    def test_randy_standy(self):
        self.assertSplit("Randy Standy Stand Tunes", [
            ("Conductor", 1, 7), ("Flute", 8, 8), ("Clarinet 1", 9, 9),
            ("Clarinet 2", 10, 10), ("Bass Clarinet", 11, 11), ("Alto Saxophone", 12, 12),
            ("Tenor Saxophone", 13, 13), ("Baritone Saxophone", 14, 14), ("Trumpet 1", 15, 15),
            ("Trumpet 2", 16, 16), ("Mellophone", 17, 17), ("Horn", 18, 18), ("Low Brass B.C.", 19, 19),
            ("Low Brass T.C.", 20, 20), ("Tuba", 21, 21), ("Electric Bass", 22, 22), ("Mallets", 23, 23),
            ("Snare Drum", 24, 24), ("Tenor Drums", 25, 25), ("Bass Drum", 26, 26), ("Cymbals", 27, 27)])

    def test_three_star_polka(self):
        self.assertSplit("ThreeStarPolka", [
            ("Cornet Solo", 1, 2), ("Piccolo", 3, 4), ("Flute", 5, 6), ("Oboe", 7, 8), ("Clarinet in E♭", 9, 10),
            ("Clarinet in B♭ Solo", 11, 12), ("Clarinet in B♭ 2", 13, 14), ("Clarinet in B♭ 3", 15, 16),
            ("Soprano Saxophone", 17, 17), ("Alto Saxophone", 18, 18), ("Tenor Saxophone", 19, 19),
            ("Baritone Saxophone", 20, 20), ("Conductor", 21, 22), ("Cornet 2 & 3", 23, 24),
            ("Alto Horn 1", 25, 26), ("Alto Horn 2", 27, 29), ("Trombone 1", 30, 33), ("Trombone 2", 34, 37),
            ("Trombone 3", 38, 40), ("Baritone T.C.", 41, 42), ("Baritone B.C.", 43, 44), ("Bass", 45, 46),
            ("Snare Drum", 47, 47), ("Bass Drum", 48, 48)])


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
