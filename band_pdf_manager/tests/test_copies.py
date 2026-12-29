"""Finding the extra copies of a part in a score (copies.py), and saving one of each."""
import io
import os
import random
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fitz  # noqa: E402
from PIL import Image, ImageFilter  # noqa: E402

import bookmarks  # noqa: E402
import copies  # noqa: E402
import pdf_page_titles as ppt  # noqa: E402
import splits  # noqa: E402
import test_reopen as reopen_tests  # noqa: E402  (as a module, so its tests are not collected twice)
from part_names import OcrLine  # noqa: E402

BLANK = "blank"


def draw(page, music):
    """A page of made-up music: the same for the same `music`, and otherwise different notes on the same staves."""
    rng = random.Random(music)
    page.insert_text((60, 60), "Sleigh Ride", fontsize=20)
    shape = page.new_shape()  # drawing it all at once is much quicker
    for top in range(110, 740, 60):
        for line in range(5):
            shape.draw_line((50, top + 6 * line), (560, top + 6 * line))
        for x in range(70, 550, 14):
            y = top + 3 * rng.randint(-1, 9)
            shape.draw_rect((x - 3, y - 3, x + 3, y + 3))
            shape.draw_line((x + 3, y), (x + 3, y - 18))
    shape.finish(color=0, fill=0, width=0.6)
    shape.commit()


def rescanned(page, turn, noise=14, blur=0.5):
    """The picture of a page as another scan of it: turned a little, moved, blurred and speckled."""
    pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), colorspace=fitz.csGRAY)
    image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    image = image.rotate(turn, fillcolor=255, resample=Image.BICUBIC, translate=(9, -7)).filter(ImageFilter.GaussianBlur(blur))
    speckle = Image.effect_noise(image.size, noise)
    out = io.BytesIO()
    Image.blend(image, speckle, 0.12).save(out, "PNG")
    return out.getvalue()


def make_score(path, pages, scanned=False):
    """A PDF with a page for each of `pages`: what is on it (see draw), or BLANK. scanned: a repeated page is a rescan."""
    with fitz.open() as doc, fitz.open() as prints:
        seen = {}
        for music in pages:
            page = doc.new_page(width=612, height=792)
            if music == BLANK:
                continue
            if scanned and music in seen:
                turn = 0.4 * (-1) ** seen[music]
                source = prints.new_page(width=612, height=792)
                draw(source, music)
                page.insert_image(page.rect, stream=rescanned(source, turn))
            else:
                draw(page, music)
            seen[music] = seen.get(music, 0) + 1
        doc.save(path)


class CopiesTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pdf = os.path.join(folder.name, "score.pdf")

    def split(self, *pages, scanned=False):
        """pages are (what OCR read, what is drawn). Returns [(name, first, last, is a copy)] and the proposal."""
        make_score(self.pdf, [music for _, music in pages], scanned)
        proposal = ppt.propose_split([lines for lines, _ in pages], self.pdf)
        return [(s["name"], s["first"], s["last"], s.get("copy", False)) for s in proposal["segments"]], proposal


FLUTE = [(["Flute"], "f1"), ([], "f2")]
TUBA = [(["Tuba"], "t1")]


class FindCopiesTests(CopiesTestCase):
    def test_copies_of_each_part(self):
        for scanned in (False, True):
            found, proposal = self.split(*FLUTE * 3, *TUBA * 2, scanned=scanned)
            self.assertEqual(found, [("Flute", 1, 2, False), ("Flute", 3, 4, True), ("Flute", 5, 6, True),
                                     ("Tuba", 7, 7, False), ("Tuba", 8, 8, True)], scanned)
            self.assertEqual(splits.copy_counts(proposal["segments"]), {"Flute": 3, "Tuba": 2})
            self.assertEqual(splits.split_to_files(proposal["segments"]), [("Flute", [0, 1]), ("Tuba", [6])])

    def test_the_whole_set_twice(self):
        found, _ = self.split(*FLUTE, *TUBA, *FLUTE, *TUBA)
        self.assertEqual(found, [("Flute", 1, 2, False), ("Tuba", 3, 3, False), ("Flute", 4, 5, True), ("Tuba", 6, 6, True)])

    def test_other_versions_of_a_part_are_not_copies(self):
        # as a trombone part in tenor and in bass clef: the same words, but other notes
        page = ["Sleigh Ride", "Trombone 2", "Allegro", "mf", "Carl Fischer, New York"]
        self.assertEqual(self.split((page, "tenor clef"), (page, "bass clef"))[0], [("Trombone 2", 1, 2, False)])
        # each version may have copies of its own
        found, proposal = self.split((page, "a"), (page, "a"), (page, "a"), (page, "b"), (page, "b"), (page, "b"))
        self.assertEqual([first for _, first, _, copy in found if not copy], [1, 4])
        self.assertEqual(splits.copy_counts(proposal["segments"]), {"Trombone 2": 3})

    def test_a_copy_with_a_page_missing_is_not_the_one_kept(self):
        found, _ = self.split((["Flute"], "f1"), *FLUTE)
        self.assertEqual(found, [("Flute", 1, 1, True), ("Flute", 2, 3, False)])

    def test_a_page_that_is_in_no_other_copy_is_always_saved(self):
        found, _ = self.split(*FLUTE, (["Flute"], "f1"), ([], "f2"), ([], "an extra page"))
        self.assertEqual([(first, last) for _, first, last, copy in found if not copy], [(3, 5)])

    def test_blank_backs_go_with_their_copy(self):
        found, _ = self.split((["Tuba"], "t1"), ([], BLANK), (["Tuba"], "t1"), ([], BLANK))
        self.assertEqual(found, [("Tuba", 1, 2, False), ("Tuba", 3, 4, True)])
        # and blank pages are not copies of one another
        self.assertEqual(self.split((["Tuba"], BLANK), ([], BLANK))[0], [("Tuba", 1, 2, False)])

    def test_a_failure_shows_the_split_without_copies(self):
        with mock.patch.object(copies, "mark", side_effect=RuntimeError("odd page")), self.assertLogs(level="ERROR"):
            found, _ = self.split(*TUBA * 2)
        self.assertEqual(found, [("Tuba", 1, 2, False)])


class ExpectedCopiesTests(CopiesTestCase):
    """Pages that are only nearly alike are copies when the parts list or the page numbers say there are some."""
    LIST = (["Conductor", "INSTRUMENTATION", "4 - Flute", "2 - Oboe", "3 - Bb Trumpet 1", "1 - Tuba"], "list")

    def setUp(self):
        super().setUp()
        between = tuple((a + b) / 2 for a, b in zip(copies.SAME, copies.NEARLY))
        alike = mock.patch.object(copies, "_alike", return_value=between)
        alike.start()
        self.addCleanup(alike.stop)

    def copies_in(self, *pages):
        return sum(copy for *_, copy in self.split(*pages)[0])

    def test_a_list_the_pages_fit(self):
        self.assertEqual(self.copies_in((["Oboe"], "a"), (["Oboe"], "b")), 0)
        found, proposal = self.split(self.LIST, (["Oboe"], "a"), (["Oboe"], "b"))
        self.assertEqual(found, [("Conductor", 1, 1, False), ("Oboe", 2, 2, False), ("Oboe", 3, 3, True)])
        self.assertEqual(proposal["listed"], {"page": 1, "counts": {"Oboe": 2}})
        self.assertEqual(self.copies_in(self.LIST, (["Flute"], "a"), (["Flute"], "b"), (["Flute"], "c")), 0)

    def test_page_numbers_that_start_again(self):
        pages = [(["Flute", f"{n}/2"], f"p{n}") for n in (1, 2, 1, 2)]
        self.assertGreater(self.copies_in(*pages), 0)
        self.assertEqual(self.copies_in(*pages[:2]), 0)

    def test_the_list_is_not_enough_by_itself(self):
        # a publisher's list gives 2 oboes, but the PDF has one, of 2 pages
        with mock.patch.object(copies, "_alike", return_value=(0.44, 0.2)):
            self.assertEqual(self.copies_in(self.LIST, (["Oboe"], "a"), (["Oboe"], "b")), 0)


class PartsListTests(unittest.TestCase):
    def read(self, *lines):
        found = copies.listed_copies([["Sleigh Ride"], list(lines)])
        return found and [(p["count"], p["instrument"], p["number"]) for p in found["parts"]]

    def test_counts_before_the_names(self):
        self.assertEqual(
            self.read("INSTRUMENTATION", "1 - Conductor", "4 - Flute 1", "2- Oboe", "3 1st Bb Clarinet", "2 F Horn 1",
                      "2 - Baritone B.C.", "2 - Percussion 1 (Snare Drum, Bass Drum, Toms)", "Extra Parts U.S. $2.00"),
            [(4, "flute", "1"), (2, "oboe", None), (3, "clarinet", "1"), (2, "horn", "1"), (2, "baritone", None),
             (2, "percussion", "1")])

    def test_several_on_one_line(self):
        self.assertEqual(self.read("4 - Bb Clarinet 1 4 Bb Clarinet 2 4- Bb Clarinet 3 1- Eb Alto Clarinet 2 - Oboe"),
                         [(4, "clarinet", "1"), (4, "clarinet", "2"), (4, "clarinet", "3"), (1, "alto clarinet", None),
                          (2, "oboe", None)])

    def test_counts_after_the_names(self):
        self.assertEqual(self.read("Instrumentation", "1st C Flute ..... 4", "Oboe 2", "Eb Alto Saxophone (2)", "Tuba x4"),
                         [(4, "flute", "1"), (2, "oboe", None), (2, "alto saxophone", None), (4, "tuba", None)])

    def test_counts_read_apart_from_the_names(self):
        lines = [(f"{n} -", 0.3, row) for row, n in enumerate((4, 2, 2, 3))]
        lines += [(name, 0.4, row) for row, name in enumerate(("Flute", "Oboe", "Bassoon", "Tuba"))]
        placed = [OcrLine(text, (left, 0.3 + 0.03 * row, left + 0.05, 0.32 + 0.03 * row)) for text, left, row in lines]
        self.assertEqual(self.read(*placed), [(4, "flute", None), (2, "oboe", None), (2, "bassoon", None), (3, "tuba", None)])

    def test_part_numbers_are_not_counts(self):
        self.assertIsNone(self.read("Instrumentation", "Flute 1", "Flute 2", "Oboe", "Trumpet 1", "Trumpet 2", "Tuba"))
        self.assertIsNone(self.read("Instrumentation", "Flute 1", "Flute 2", "Clarinet 1", "Clarinet 2", "Trumpet 1"))
        self.assertIsNone(self.read("1 Flute", "2 Flute", "1 Clarinet", "2 Clarinet"))

    def test_only_near_the_start(self):
        self.assertIsNone(copies.listed_copies([[]] * copies.LIST_PAGES + [["4 Flute", "2 Oboe", "2 Bassoon", "3 Tuba"]]))


class PageNumberTests(unittest.TestCase):
    def test_read_from_the_top_or_bottom(self):
        for line, number in (("1/3", 1), ("Page 2 of 3", 2), ("Flute p. 2", 2), ("Trumpet 1 - 2", 2), ("Sleigh Ride - 3", 3),
                             ("Flute 2", None), ("4/3", None)):
            self.assertEqual(copies.page_number([line, "Allegro"]), number, line)
        self.assertIsNone(copies.page_number([OcrLine("2/4", (0.1, 0.4, 0.2, 0.5))]))  # a time signature in the music

    def test_starting_again(self):
        for numbers in ([1, 2, 3, 1, 2, 3], [None, 2, None, 2], [1, 1]):
            self.assertTrue(copies.numbers_start_again(numbers), numbers)
        for numbers in ([1, 2, 3], [None, 2], [None, None], [1, 3, 1], [2, 1], []):
            self.assertFalse(copies.numbers_start_again(numbers), numbers)


def seg(name, first, last, **more):
    return {"name": name, "first": first, "last": last, "skip": False, "folder": None, **more}


class SavingCopiesTests(unittest.TestCase):
    def test_a_copy_with_no_part_becomes_the_part(self):
        sent = [seg("Flute 1", 1, 2), seg("Flute", 3, 4, copy=True), seg("flute", 5, 6, copy=True)]
        segments, problems = splits.validate_split({"segments": sent}, 6)
        self.assertEqual((problems, [s.get("copy", False) for s in segments]), ([], [False, False, True]))
        self.assertEqual(splits.split_to_files(segments), [("Flute 1", [0, 1]), ("Flute 2", [2, 3])])
        self.assertEqual(splits.copy_counts(segments), {"Flute 2": 2})
        self.assertEqual(splits.validate_split({"segments": [seg("Tuba", 1, 6, copy="yes")]}, 6)[1][0]["segment"], 0)

    def test_folders_go_with_the_part_that_is_saved(self):
        segments = [seg("Flute", 1, 1, copy=True, folder="A"), seg("Flute", 2, 2), seg("Tuba", 3, 3, folder="B")]
        self.assertEqual(splits.drive_folders(segments), [None, "B"])

    def test_bookmarks_remember_copies(self):
        with tempfile.TemporaryDirectory() as folder:
            score, saved = os.path.join(folder, "a.pdf"), os.path.join(folder, "b.pdf")
            make_score(score, ["f", "f", "f", "t"])
            segments = [seg("Flute", 1, 1), seg("Flute", 2, 2, copy=True), seg("Flute", 3, 3, copy=True), seg("Tuba", 4, 4)]
            bookmarks.write(score, saved, segments, splits.segment_names(segments))
            with fitz.open(saved) as doc:
                self.assertEqual([t[1] for t in doc.get_toc()], ["Flute", "Flute (copy 2)", "Flute (copy 3)", "Tuba"])
            self.assertEqual([(s["name"], s.get("copy", False)) for s in bookmarks.read(saved)["segments"]],
                             [("Flute", False), ("Flute", True), ("Flute", True), ("Tuba", False)])


class CopiesInDriveTests(reopen_tests.ReopenTestCase):
    SPLIT = [seg("Flute", 1, 1), seg("Flute", 2, 2, copy=True), seg("Flute", 3, 3, copy=True), seg("Tuba", 4, 6)]

    def test_one_is_saved_and_the_rest_counted(self):
        files = self.drive.of_score(self.job_id)
        self.assertEqual({name: pages for name, (_, pages, _) in files.items()},
                         {"Carol.pdf": [0, 1, 2, 3, 4, 5], "Carol - Flute.pdf": [0], "Carol - Tuba.pdf": [3, 4, 5]})
        [score] = self.call("get", "/files")
        self.assertEqual({p["instrument"]: p["copies"] for p in score["parts"]}, {"Flute": 3, "Tuba": 1})

    def test_change_parts_starts_with_the_copies_and_can_change_them(self):
        before = self.drive.of_score(self.job_id)
        new_id = self.reopen()
        self.assertEqual([s.get("copy", False) for s in self.proposal(new_id)["proposed_split"]["segments"]],
                         [False, True, True, False])
        self.save(new_id, [seg("Flute", 1, 1), seg("Flute", 2, 2, copy=True), seg("Oboe", 3, 3), seg("Tuba", 4, 6)])
        [score] = self.call("get", "/files")
        self.assertEqual({p["instrument"]: p["copies"] for p in score["parts"]}, {"Flute": 2, "Oboe": 1, "Tuba": 1})
        self.assertEqual(self.drive.of_score(self.job_id)["Carol - Flute.pdf"], before["Carol - Flute.pdf"])  # the same file


if __name__ == "__main__":
    unittest.main()
