"""job_files: the same tests for files on this machine and in Cloud Storage (an in-memory bucket here;
plan step G3 tries a real one)."""
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

from google.api_core.exceptions import NotFound  # noqa: E402

import job_files  # noqa: E402


class FakeBlob:
    """The parts of google.cloud.storage.Blob that job_files uses."""

    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    def upload_from_file(self, f, content_type=None):
        self.bucket.objects[self.name] = (f.read(), content_type)

    def upload_from_filename(self, path, content_type=None):
        with open(path, "rb") as f:
            self.upload_from_file(f, content_type)

    def download_as_bytes(self):
        if self.name not in self.bucket.objects:
            raise NotFound(self.name)
        return self.bucket.objects[self.name][0]

    def download_to_filename(self, path):
        data = self.download_as_bytes()
        with open(path, "wb") as f:
            f.write(data)

    def delete(self):
        if self.bucket.objects.pop(self.name, None) is None:
            raise NotFound(self.name)


class FakeListing:
    def __init__(self, blobs, prefixes):
        self._blobs, self.prefixes = blobs, set()
        self._prefixes = prefixes

    def __iter__(self):
        self.prefixes = self._prefixes  # like the real listing: known once it has been read
        return iter(self._blobs)


class FakeBucket:
    """The parts of google.cloud.storage.Bucket that job_files uses, in memory."""

    def __init__(self):
        self.objects = {}  # name -> (bytes, content type)

    def blob(self, name):
        return FakeBlob(self, name)

    def list_blobs(self, prefix="", delimiter=None):
        names = sorted(n for n in self.objects if n.startswith(prefix))
        if delimiter is None:
            return FakeListing([FakeBlob(self, n) for n in names], set())
        blobs, prefixes = [], set()
        for name in names:
            rest = name[len(prefix):]
            if delimiter in rest:
                prefixes.add(prefix + rest.split(delimiter)[0] + delimiter)
            else:
                blobs.append(FakeBlob(self, name))
        return FakeListing(blobs, prefixes)


class Upload:
    """Like werkzeug's FileStorage: the file is in .stream."""

    def __init__(self, data):
        self.stream = io.BytesIO(data)


class JobFilesContract:
    """What every kind of job files must do; subclasses say which kind."""

    def make_files(self):
        raise NotImplementedError

    def setUp(self):
        self.files = self.make_files()

    def write_pages(self, job_id, count):
        with self.files.workspace(job_id) as work:
            os.makedirs(os.path.join(work, job_files.PAGES_DIR), exist_ok=True)
            for n in range(1, count + 1):
                with open(os.path.join(work, job_files.PAGES_DIR, f"{n}.png"), "wb") as f:
                    f.write(b"png %d" % n)

    def test_workspace_has_the_uploaded_score(self):
        self.files.save_score("job1", Upload(b"%PDF-1.7 score"))
        with self.files.workspace("job1") as work:
            with open(os.path.join(work, job_files.SCORE_NAME), "rb") as f:
                self.assertEqual(f.read(), b"%PDF-1.7 score")

    def test_pages_written_in_the_workspace_can_be_read(self):
        self.files.save_score("job1", Upload(b"%PDF"))
        self.write_pages("job1", 3)
        self.assertEqual(self.files.read_page("job1", 2), b"png 2")
        self.assertIsNone(self.files.read_page("job1", 4))
        self.assertIsNone(self.files.read_page("other", 1))

    def test_pages_from_failed_work_are_not_kept(self):
        self.files.save_score("job1", Upload(b"%PDF"))
        with self.assertRaises(RuntimeError):
            with self.files.workspace("job1") as work:
                os.makedirs(os.path.join(work, job_files.PAGES_DIR))
                with open(os.path.join(work, job_files.PAGES_DIR, "1.png"), "wb") as f:
                    f.write(b"png")
                raise RuntimeError("OCR failed")
        if isinstance(self.files, job_files.CloudStorageFiles):  # locally the job's folder is the workspace
            self.assertIsNone(self.files.read_page("job1", 1))

    def test_job_ids_and_delete(self):
        self.assertEqual(sorted(self.files.job_ids()), [])
        for job_id in ("a", "b"):
            self.files.save_score(job_id, Upload(b"%PDF"))
        self.write_pages("a", 2)
        self.assertEqual(sorted(self.files.job_ids()), ["a", "b"])
        self.files.delete("a")
        self.assertEqual(sorted(self.files.job_ids()), ["b"])
        self.assertIsNone(self.files.read_page("a", 1))
        self.files.delete("a")  # deleting twice is fine
        self.files.delete("never-existed")


class LocalFilesTest(JobFilesContract, unittest.TestCase):
    def make_files(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        patcher = mock.patch.object(job_files, "WORK_DIR", os.path.join(tmp, "work"))
        patcher.start()
        self.addCleanup(patcher.stop)
        return job_files.LocalFiles()


class CloudStorageFilesTest(JobFilesContract, unittest.TestCase):
    def make_files(self):
        self.bucket = FakeBucket()
        return job_files.CloudStorageFiles(self.bucket)

    def test_object_names_and_types(self):
        self.files.save_score("job1", Upload(b"%PDF"))
        self.write_pages("job1", 1)
        self.assertEqual({name: kind for name, (_, kind) in self.bucket.objects.items()},
                         {"work/job1/score.pdf": "application/pdf", "work/job1/pages/1.png": "image/png"})

    def test_workspace_is_temporary(self):
        self.files.save_score("job1", Upload(b"%PDF"))
        with self.files.workspace("job1") as work:
            pass
        self.assertFalse(os.path.exists(work))

    def test_delete_of_one_job_leaves_a_job_whose_id_starts_the_same(self):
        for job_id in ("ab", "abc"):
            self.files.save_score(job_id, Upload(b"%PDF"))
        self.files.delete("ab")
        self.assertEqual(self.files.job_ids(), ["abc"])


class ChoiceTest(unittest.TestCase):
    def test_local_by_default(self):
        with mock.patch.dict(os.environ, clear=True), mock.patch.dict(job_files._current, clear=True):
            self.assertIsInstance(job_files.current(), job_files.LocalFiles)

    def test_cloud_storage(self):
        with mock.patch.dict(os.environ, {"BPM_FILES": "gcs"}), mock.patch.dict(job_files._current, clear=True):
            self.assertIsInstance(job_files.current(), job_files.CloudStorageFiles)

    def test_cloud_storage_needs_a_bucket(self):
        with mock.patch.dict(os.environ, {"BPM_FILES": "gcs"}, clear=True), \
                mock.patch.dict(job_files._current, clear=True), self.assertRaisesRegex(ValueError, "BPM_BUCKET"):
            job_files.current().bucket

    def test_unknown(self):
        with mock.patch.dict(os.environ, {"BPM_FILES": "s3"}), self.assertRaises(ValueError):
            job_files.current()


if __name__ == "__main__":
    unittest.main()
