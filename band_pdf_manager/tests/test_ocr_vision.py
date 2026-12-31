"""Tests for reading pages with Google Cloud Vision. Vision itself is faked: nothing is sent to Google.

Run from band_pdf_manager/:  python -m unittest discover -s tests -p "test_*.py"
"""
import base64
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

import fitz  # noqa: E402
import requests  # noqa: E402

import ocr_vision  # noqa: E402
import part_names  # noqa: E402
import pdf_page_titles as ppt  # noqa: E402
import vision_answers  # noqa: E402


def make_pdf(path, n_pages):
    doc = fitz.open()
    for i in range(n_pages):
        doc.new_page(width=100 + i, height=100)
    doc.save(path)
    doc.close()


class FakeResponse:
    def __init__(self, status_code=200, body=None, text=""):
        self.status_code, self._body, self.text = status_code, body, text

    def json(self):
        return self._body


def answer(*page_texts):
    """What Vision returns for some images: full text per image, None for an image with no text."""
    return FakeResponse(body={"responses": [
        {"textAnnotations": [{"description": text}, {"description": "word"}]} if text is not None else {}
        for text in page_texts]})


class LinesFromTest(unittest.TestCase):
    def test_full_text_becomes_lines(self):
        response = {"textAnnotations": [{"description": "Bb Trumpet 2\n  Allegro \n\nmf\n"}, {"description": "Bb"}]}
        self.assertEqual(ocr_vision.lines_from(response), ["Bb Trumpet 2", "Allegro", "mf"])

    def test_no_text(self):
        self.assertEqual(ocr_vision.lines_from({}), [])
        self.assertEqual(ocr_vision.lines_from({"textAnnotations": []}), [])

    def test_error_for_one_image(self):
        with self.assertRaisesRegex(ocr_vision.VisionError, "Bad image"):
            ocr_vision.lines_from({"error": {"code": 3, "message": "Bad image data"}})

    def test_lines_know_where_they_are_from_their_words(self):
        def word(text, x0, y0, x1, y1):
            return {"description": text, "boundingPoly": {"vertices": [
                {"x": x0, "y": y0}, {"x": x1, "y": y0}, {"x": x1, "y": y1}, {"x": x0, "y": y1}]}}
        response = {"textAnnotations": [
            {"description": "Horn in F 2\nAllegro.\n"},
            word("Horn", 50, 40, 120, 60), word("in", 130, 40, 150, 60), word("F", 160, 40, 170, 60),
            word("2", 180, 40, 190, 60), word("Allegro", 500, 900, 600, 920), word(".", 600, 900, 605, 920)]}
        lines = ocr_vision.lines_from(response, (1000, 1000))
        self.assertEqual(lines, ["Horn in F 2", "Allegro."])
        self.assertEqual(lines[0].box, (0.05, 0.04, 0.19, 0.06))
        self.assertEqual(lines[1].box, (0.5, 0.9, 0.605, 0.92))

    def test_words_that_do_not_line_up_give_no_box(self):
        response = {"textAnnotations": [{"description": "Horn 2\nAllegro"},
                                        {"description": "Horn", "boundingPoly": {"vertices": [{"x": 1, "y": 1}]}},
                                        {"description": "3", "boundingPoly": {"vertices": [{"x": 1, "y": 1}]}}]}
        lines = ocr_vision.lines_from(response, (100, 100))
        self.assertEqual([line.box for line in lines], [None, None])
        self.assertIsNone(ocr_vision.lines_from(response)[0].box)

    def test_image_size_from_a_png(self):
        doc = fitz.open()
        doc.new_page(width=100, height=50)
        png = ocr_vision.page_image(doc.load_page(0))
        doc.close()
        self.assertEqual(ocr_vision.image_size(png), (200, 100))
        self.assertIsNone(ocr_vision.image_size(b"not a png"))


class AnnotateTest(unittest.TestCase):
    def setUp(self):
        self.post = mock.Mock(return_value=answer("Tuba", None))
        patcher = mock.patch.object(ocr_vision, "session", return_value=mock.Mock(post=self.post))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sends_images_and_returns_lines_per_image(self):
        self.assertEqual(ocr_vision.annotate([b"png-1", b"png-2"]), [["Tuba"], []])
        body = self.post.call_args.kwargs["json"]
        self.assertEqual(len(body["requests"]), 2)
        self.assertEqual(base64.b64decode(body["requests"][0]["image"]["content"]), b"png-1")
        self.assertEqual(body["requests"][0]["features"], [{"type": "TEXT_DETECTION"}])

    def test_http_error(self):
        self.post.return_value = FakeResponse(403, text="Cloud Vision API has not been used in project")
        with self.assertRaisesRegex(ocr_vision.VisionError, "HTTP 403.*has not been used"):
            ocr_vision.annotate([b"png"])

    def test_network_error(self):
        self.post.side_effect = requests.ConnectionError("no route")
        with self.assertRaisesRegex(ocr_vision.VisionError, "Could not reach Vision"):
            ocr_vision.annotate([b"png"])

    def test_missing_answers(self):
        self.post.return_value = answer("Tuba")
        with self.assertRaisesRegex(ocr_vision.VisionError, "1 of 2"):
            ocr_vision.annotate([b"a", b"b"])


def use_temp_db_and_no_metric(test):
    """A database of the test's own, and no usage reports to Cloud Monitoring (they are recorded instead)."""
    import db
    tmp = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, tmp)
    test.reported = []
    from fresh_store import use_fresh_store
    use_fresh_store(test, os.path.join(tmp, "test.sqlite3"))
    for patcher in [mock.patch.object(ocr_vision.usage_metric, "report", side_effect=test.reported.append),
                    mock.patch.object(ocr_vision, "this_month", return_value="2026-12")]:
        patcher.start()
        test.addCleanup(patcher.stop)
    return db


class ReadPagesWithVisionTest(unittest.TestCase):
    def setUp(self):
        self.db = use_temp_db_and_no_metric(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.pdf = os.path.join(self.dir, "score.pdf")
        make_pdf(self.pdf, 6)

    def test_pages_are_read_a_few_per_request_and_previews_saved(self):
        texts = iter([["Tuba"], [], ["Horn"], ["Horn"], ["Flute"], []])
        calls = []

        def fake_annotate(images):
            calls.append(len(images))
            for image in images:
                self.assertTrue(image.startswith(b"\x89PNG"))
            return [next(texts) for _ in images]

        pages_dir = os.path.join(self.dir, "pages")
        with mock.patch.object(ocr_vision, "BATCH", 4), mock.patch.object(ocr_vision, "annotate", side_effect=fake_annotate), \
                mock.patch.object(ppt, "image_to_text", side_effect=AssertionError("EasyOCR must not be used")):
            result = ppt.read_pages(self.pdf, pages_dir, engine="vision")
        self.assertEqual(result, [["Tuba"], [], ["Horn"], ["Horn"], ["Flute"], []])
        self.assertEqual(calls, [4, 2])
        self.assertEqual(len(os.listdir(pages_dir)), 6)

    def test_page_images_are_twice_the_page_size_in_grey(self):
        with fitz.open(self.pdf) as doc:
            pixmap = fitz.Pixmap(ocr_vision.page_image(doc.load_page(2)))
        self.assertEqual((pixmap.width, pixmap.n), (204, 1))  # page 3 is 102 points wide

    def test_max_pages(self):
        with mock.patch.object(ocr_vision, "annotate", side_effect=lambda images: [[] for _ in images]) as annotate:
            self.assertEqual(ppt.read_pages(self.pdf, max_pages=2, engine="vision"), [[], []])
        self.assertEqual(annotate.call_count, 1)


class MonthlyLimitTest(unittest.TestCase):
    def setUp(self):
        self.db = use_temp_db_and_no_metric(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.pdf = os.path.join(self.dir, "score.pdf")
        make_pdf(self.pdf, 6)
        self.annotate = mock.Mock(side_effect=lambda images: [[] for _ in images])
        patcher = mock.patch.object(ocr_vision, "annotate", self.annotate)
        patcher.start()
        self.addCleanup(patcher.stop)

    def read(self):
        return ppt.read_pages(self.pdf, engine="vision")

    def test_pages_are_counted_and_reported(self):
        with mock.patch.object(ocr_vision, "MONTHLY_PAGES", 20):
            self.read()
            self.read()
        self.assertEqual(self.db.vision_pages_used("2026-12"), 12)
        self.assertEqual(self.reported, [6, 12])

    def test_score_that_would_pass_the_limit_is_not_sent(self):
        with mock.patch.object(ocr_vision, "MONTHLY_PAGES", 10):
            self.read()
            with self.assertRaises(ocr_vision.VisionLimitError) as caught:
                self.read()
        self.assertEqual(self.annotate.call_count, 2)  # only the first score's 6 pages, in 2 requests
        self.assertEqual(self.db.vision_pages_used("2026-12"), 6)
        self.assertIn("only 4 of this month's 10 pages", caught.exception.user_message)

    def test_exactly_at_the_limit_is_allowed(self):
        with mock.patch.object(ocr_vision, "MONTHLY_PAGES", 6):
            self.read()
        self.assertEqual(self.db.vision_pages_used("2026-12"), 6)

    def test_each_month_has_its_own_count(self):
        with mock.patch.object(ocr_vision, "MONTHLY_PAGES", 6):
            self.read()
            with mock.patch.object(ocr_vision, "this_month", return_value="2027-01"):
                self.read()
        self.assertEqual((self.db.vision_pages_used("2026-12"), self.db.vision_pages_used("2027-01")), (6, 6))

    def test_pages_not_read_are_given_back(self):
        self.annotate.side_effect = [[[], [], [], []], ocr_vision.VisionError("HTTP 503")]
        with self.assertRaises(ocr_vision.VisionError):
            self.read()
        self.assertEqual(self.db.vision_pages_used("2026-12"), 4)
        self.assertEqual(self.reported, [4])


class UsageMetricTest(unittest.TestCase):
    def test_reports_the_months_pages_to_cloud_monitoring(self):
        post = mock.Mock(return_value=FakeResponse(200, {}))
        with mock.patch.object(ocr_vision, "session", return_value=mock.Mock(post=post)), \
                mock.patch.dict(os.environ, {"BPM_GCP_PROJECT": "band-pdf-manager"}):
            ocr_vision.usage_metric.report(512)
        url, body = post.call_args.args[0], post.call_args.kwargs["json"]
        self.assertEqual(url, "https://monitoring.googleapis.com/v3/projects/band-pdf-manager/timeSeries")
        series = body["timeSeries"][0]
        self.assertEqual(series["metric"]["type"], ocr_vision._UsageMetric.TYPE)
        self.assertEqual(series["points"][0]["value"], {"int64Value": "512"})

    def test_a_failed_report_only_logs(self):
        with mock.patch.object(ocr_vision, "session", side_effect=RuntimeError("no credentials")), \
                mock.patch.dict(os.environ, {"BPM_GCP_PROJECT": "p"}), \
                self.assertLogs("ocr_vision", "WARNING"):
            ocr_vision.usage_metric.report(5)


class ReserveVisionPagesTest(unittest.TestCase):
    def setUp(self):
        self.db = use_temp_db_and_no_metric(self)

    def test_all_or_nothing(self):
        self.assertEqual(self.db.reserve_vision_pages("2026-12", 700, 1000), 700)
        self.assertIsNone(self.db.reserve_vision_pages("2026-12", 301, 1000))
        self.assertEqual(self.db.vision_pages_used("2026-12"), 700)
        self.assertEqual(self.db.reserve_vision_pages("2026-12", 300, 1000), 1000)

    def test_release_never_goes_below_zero(self):
        self.db.reserve_vision_pages("2026-12", 3, 10)
        self.db.release_vision_pages("2026-12", 5)
        self.assertEqual(self.db.vision_pages_used("2026-12"), 0)


class EngineChoiceTest(unittest.TestCase):
    def test_default_is_vision(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BPM_OCR", None)
            self.assertEqual(ppt.ocr_engine(), "vision")

    def test_easyocr_is_the_alternate_route(self):
        with mock.patch.dict(os.environ, {"BPM_OCR": " EasyOCR "}):
            self.assertEqual(ppt.ocr_engine(), "easyocr")

    def test_default_read_uses_vision(self):
        pdf = os.path.join(tempfile.mkdtemp(), "score.pdf")
        self.addCleanup(shutil.rmtree, os.path.dirname(pdf))
        make_pdf(pdf, 2)
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(ocr_vision, "read_pdf_pages", return_value=[["Tuba"], []]) as vision, \
                mock.patch.object(ppt, "image_to_text", side_effect=AssertionError("EasyOCR must not be used")):
            os.environ.pop("BPM_OCR", None)
            self.assertEqual(ppt.read_pages(pdf), [["Tuba"], []])
        self.assertEqual(vision.call_count, 1)

    def test_unknown_engine(self):
        with mock.patch.dict(os.environ, {"BPM_OCR": "tesseract"}):
            with self.assertRaisesRegex(ValueError, "tesseract"):
                ppt.ocr_engine()


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import compare_ocr  # noqa: E402


class CompareOcrTest(unittest.TestCase):
    def test_pages_put_in_different_parts(self):
        easy = ppt.propose_split([["Score"], ["Tuba"], ["Tuba - 2"], ["Horn"]])
        vision = ppt.propose_split([["Score"], ["Tuba"], ["Horn"], ["Horn"]])
        self.assertEqual(compare_ocr.differences({"easyocr": easy, "vision": vision}),
                         [(3, {"easyocr": "Tuba", "vision": "Horn"})])
        self.assertEqual(compare_ocr.differences({"easyocr": easy, "vision": easy}), [])

    def test_summary(self):
        proposal = ppt.propose_split([["Score"], ["Tuba"], ["Tuba"]])
        self.assertEqual(compare_ocr.summary(proposal), ["Unlabelled pages (not saved): 1", "Tuba: 2-3"])

    def test_runs_both_engines_and_saves_raw_text(self):
        pdf = os.path.join(tempfile.mkdtemp(), "Song.pdf")
        self.addCleanup(shutil.rmtree, os.path.dirname(pdf))
        make_pdf(pdf, 2)
        out = os.path.join(os.path.dirname(pdf), "out")
        fake = {"easyocr": [["Tuba"], ["Tuba"]], "vision": [["Tuba"], ["Horn"]]}
        with mock.patch.object(ppt, "read_pages", side_effect=lambda path, max_pages, engine: fake[engine]), \
                mock.patch("sys.stdout") as stdout:
            compare_ocr.main([pdf, "--save", out])
        printed = "".join(call.args[0] for call in stdout.write.call_args_list)
        self.assertIn("1 page(s) put in different parts", printed)
        self.assertIn("page 2: easyocr -> Tuba; vision -> Horn", printed)
        self.assertEqual(sorted(os.listdir(out)), ["Song.easyocr.json", "Song.vision.json"])

        # --reuse reads the saved text instead of running the OCR again
        with mock.patch.object(ppt, "read_pages", side_effect=AssertionError("should not read again")), \
                mock.patch("sys.stdout") as stdout:
            compare_ocr.main([pdf, "--save", out, "--reuse"])
        self.assertIn("page 2: easyocr -> Tuba; vision -> Horn",
                      "".join(call.args[0] for call in stdout.write.call_args_list))


if __name__ == "__main__":
    unittest.main()


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import record_vision  # noqa: E402
import dev_config  # noqa: E402


class RecordedModeTest(unittest.TestCase):
    """BPM_VISION_MODE=recorded answers from recordings, sends nothing to Google and uses none of the quota."""

    def setUp(self):
        self.db = use_temp_db_and_no_metric(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.pdf = os.path.join(self.dir, "score.pdf")
        make_pdf(self.pdf, 5)
        recording = record_vision.record(self.pdf, [["Flute 1", "Allegro"], [], ["Tuba"], ["Horn in F 2"], ["Tuba"]])
        self.recordings = os.path.join(self.dir, "recordings")
        os.makedirs(self.recordings)
        with open(os.path.join(self.recordings, "score.json"), "w", encoding="utf-8") as f:
            import json
            json.dump(recording, f)
        for patcher in [mock.patch.dict(os.environ, {"BPM_VISION_MODE": "recorded"}),
                        mock.patch.object(ocr_vision, "RECORDINGS_DIR", self.recordings),
                        mock.patch.dict(ocr_vision._recorded_sessions, clear=True),
                        mock.patch.object(ocr_vision, "session", side_effect=AssertionError("must not call Google"))]:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_answers_as_recorded(self):
        self.assertEqual(ppt.read_pages(self.pdf, engine="vision"),
                         [["Flute 1", "Allegro"], [], ["Tuba"], ["Horn in F 2"], ["Tuba"]])

    def test_recorded_positions_are_replayed(self):
        import part_names
        lines = [[part_names.OcrLine("Allegro", (0.4, 0.5, 0.6, 0.52)), part_names.OcrLine("Oboe", (0.05, 0.05, 0.2, 0.07))]]
        doc = fitz.open(self.pdf)
        try:
            page = record_vision._page(1, ocr_vision.page_image(doc.load_page(0)), lines[0])
        finally:
            doc.close()
        self.assertEqual(page["boxes"], [[0.4, 0.5, 0.6, 0.52], [0.05, 0.05, 0.2, 0.07]])
        recording = {"pages": [page]}
        with open(os.path.join(self.recordings, "score.json"), "w", encoding="utf-8") as f:
            import json
            json.dump(recording, f)
        read = ppt.read_pages(self.pdf, engine="vision", max_pages=1)[0]
        self.assertEqual(read, ["Allegro", "Oboe"])
        self.assertEqual([tuple(round(v, 2) for v in line.box) for line in read],
                         [(0.4, 0.5, 0.6, 0.52), (0.05, 0.05, 0.2, 0.07)])

    def test_recordings_without_positions_give_lines_without_boxes(self):
        self.assertIsNone(ppt.read_pages(self.pdf, engine="vision")[0][0].box)

    def test_uses_no_quota_and_reports_nothing(self):
        ppt.read_pages(self.pdf, engine="vision")
        self.assertEqual(self.db.vision_pages_used("2026-12"), 0)
        self.assertEqual(self.reported, [])

    def test_a_score_not_recorded_says_so(self):
        other = os.path.join(self.dir, "other.pdf")
        doc = fitz.open()
        doc.new_page(width=300, height=300).insert_text((10, 50), "Not recorded")
        doc.save(other)
        doc.close()
        with self.assertRaises(ocr_vision.RecordingMissing) as caught:
            ppt.read_pages(other, engine="vision")
        self.assertIn("Test mode", caught.exception.user_message)

    def test_the_test_scores_are_recorded(self):
        answers = ocr_vision.RecordedSession(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                                          "vision_recordings")).answers
        self.assertEqual(len(answers), 31 + 27 + 48)


class CachedModeTest(unittest.TestCase):
    """BPM_VISION_MODE=cached (the test site) sends a page to Google only the first time it is seen."""

    def setUp(self):
        self.db = use_temp_db_and_no_metric(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.pdf = os.path.join(self.dir, "score.pdf")
        make_pdf(self.pdf, 6)
        self.recordings = os.path.join(self.dir, "recordings")
        os.makedirs(self.recordings)
        self.sent = []
        for patcher in [mock.patch.dict(os.environ, {"BPM_VISION_MODE": "cached"}),
                        mock.patch.object(ocr_vision, "RECORDINGS_DIR", self.recordings),
                        mock.patch.dict(ocr_vision._recorded_sessions, clear=True),
                        mock.patch.object(vision_answers, "FOLDER", os.path.join(self.dir, "answers")),
                        mock.patch.object(ocr_vision, "annotate", self.annotate)]:
            patcher.start()
            self.addCleanup(patcher.stop)

    def annotate(self, images):
        """Vision, as far as these tests need it: names each page after its width, which make_pdf varies."""
        self.sent.append(len(images))
        return [[part_names.OcrLine(f"Pàrt {ocr_vision.image_size(i)[0]}", (0.1, 0.05, 1 / 3, 0.07)),
                 part_names.OcrLine("Allegro")] for i in images]

    def read(self, pdf=None):
        return ppt.read_pages(pdf or self.pdf, engine="vision")

    def used(self):
        return self.db.vision_pages_used("2026-12")

    def test_a_second_read_sends_nothing_and_answers_the_same(self):
        first = self.read()
        self.assertEqual((self.sent, self.used()), ([4, 2], 6))
        second = self.read()
        self.assertEqual((self.sent, self.used(), self.reported), ([4, 2], 6, [6]))
        self.assertEqual(second, first)
        self.assertEqual([[line.box for line in page] for page in second],
                         [[line.box for line in page] for page in first])

    def test_a_score_that_failed_half_way_sends_only_the_rest(self):
        real = self.annotate

        def fails_second_time(images):
            if self.sent:
                raise ocr_vision.VisionError("down")
            return real(images)
        with mock.patch.object(ocr_vision, "annotate", fails_second_time), self.assertRaises(ocr_vision.VisionError):
            self.read()
        self.assertEqual(self.used(), 4)
        self.assertEqual([page[0] for page in self.read()], [f"Pàrt {200 + 2 * i}" for i in range(6)])
        self.assertEqual((self.sent, self.used()), ([4, 2], 6))

    def test_recorded_pages_are_not_sent(self):
        import json
        recorded = os.path.join(self.dir, "recorded.pdf")
        make_pdf(recorded, 2)
        with open(os.path.join(self.recordings, "score.json"), "w", encoding="utf-8") as f:
            json.dump(record_vision.record(recorded, [["Flute 1"], []]), f)
        self.assertEqual([page[:1] for page in self.read()],
                         [["Flute 1"], []] + [[f"Pàrt {200 + 2 * i}"] for i in range(2, 6)])
        self.assertEqual((self.sent, self.used()), ([4], 4))

    def test_past_the_limit_only_saved_scores_can_be_read(self):
        longer = os.path.join(self.dir, "longer.pdf")
        make_pdf(longer, 9)
        with mock.patch.object(ocr_vision, "MONTHLY_PAGES", 8):
            self.read()
            with self.assertRaises(ocr_vision.VisionLimitError) as caught:
                self.read(longer)
            self.assertIn("has 3 new pages, but only 2 of this month's 8 pages", caught.exception.user_message)
            self.assertEqual(len(self.read()), 6)
        self.assertEqual(self.used(), 6)

    def test_an_answer_that_cannot_be_saved_is_still_used(self):
        with open(vision_answers.FOLDER, "w"):  # a file where the folder should go
            pass
        with self.assertLogs("vision_answers", "WARNING"):
            self.assertEqual(len(self.read()), 6)

    def test_answers_are_kept_in_the_bucket_when_hosted(self):
        from test_job_files import FakeBucket
        import job_files
        bucket = FakeBucket()
        with mock.patch.dict(os.environ, {"BPM_FILES": "gcs"}), \
                mock.patch.dict(job_files._current, {"gcs": job_files.CloudStorageFiles(bucket)}):
            first = self.read()
            self.assertEqual(self.read(), first)
            self.assertEqual(job_files.current().job_ids(), [])  # they are not mistaken for jobs, and cleaned up
        self.assertEqual(self.sent, [4, 2])
        self.assertFalse(os.path.exists(vision_answers.FOLDER))
        self.assertTrue(all(name.startswith("vision/") and name.endswith(".json") for name in bucket.objects))
        self.assertEqual(len(bucket.objects), 6)


class VisionModeTest(unittest.TestCase):
    def test_live_by_default(self):
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(ocr_vision.vision_mode(), "live")
            self.assertFalse(ocr_vision.recorded())

    def test_recorded(self):
        with mock.patch.dict(os.environ, {"BPM_VISION_MODE": " Recorded "}):
            self.assertTrue(ocr_vision.recorded())

    def test_unknown_mode(self):
        with mock.patch.dict(os.environ, {"BPM_VISION_MODE": "mock"}), self.assertRaises(ValueError):
            ocr_vision.vision_mode()


class DevConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "development.env")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("# a comment\n\nBPM_TEST_A=one\nBPM_TEST_B = \"two\"\nnot a setting\n")

    def test_sets_what_the_environment_does_not(self):
        with mock.patch.dict(os.environ, {"BPM_TEST_B": "mine"}):
            self.assertEqual(dev_config.load(self.path), {"BPM_TEST_A": "one"})
            self.assertEqual((os.environ["BPM_TEST_A"], os.environ["BPM_TEST_B"]), ("one", "mine"))

    def test_missing_file(self):
        self.assertEqual(dev_config.load(os.path.join(self.dir, "none.env")), {})

    def test_the_development_file_turns_on_recorded_mode(self):
        with mock.patch.dict(os.environ, clear=True):
            dev_config.load()
            self.assertTrue(ocr_vision.recorded())


def setUpModule():
    # the live-mode tests above expect the default, whatever the shell running them has set
    patcher = mock.patch.dict(os.environ)
    patcher.start()
    os.environ.pop("BPM_VISION_MODE", None)
    unittest.addModuleCleanup(patcher.stop)
