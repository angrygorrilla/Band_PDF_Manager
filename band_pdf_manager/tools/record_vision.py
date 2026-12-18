"""Record Google Cloud Vision's answers for a score, for recorded mode (BPM_VISION_MODE=recorded).

Each page is filed under the SHA-256 of the exact image the app sends Vision, so recorded mode answers a
request just as the API answered it. Run from band_pdf_manager/:

    # from text compare_ocr.py already saved (sends nothing to Google)
    ..\\.venv\\Scripts\\python tools\\record_vision.py score.pdf --from-saved results\\score.vision.json
    # or read the score with the live API now (counts against the month's limit)
    ..\\.venv\\Scripts\\python tools\\record_vision.py score.pdf

Recordings go in vision_recordings/<score>.json. They depend on the page images, so re-record if PyMuPDF
(pinned in requirements.txt) or ocr_vision.ZOOM changes.
"""
import argparse
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

import fitz  # noqa: E402

import ocr_vision  # noqa: E402


def record(pdf, page_text=None):
    """{score, pages: [{page, image_sha256, text}]} for a PDF; page_text is the lines Vision read on each
    page, or None to read them with the live API."""
    with fitz.open(pdf) as doc:
        images = [ocr_vision.page_image(doc.load_page(i)) for i in range(len(doc))]
        if page_text is None:
            os.environ["BPM_VISION_MODE"] = "live"
            page_text = ocr_vision.read_pdf_pages(doc, len(doc))
    if len(page_text) != len(images):
        raise SystemExit(f"{pdf} has {len(images)} pages, but the saved text has {len(page_text)}")
    return {
        "score": os.path.basename(pdf),
        "recorded": date.today().isoformat(),
        "feature": "TEXT_DETECTION",
        "zoom": ocr_vision.ZOOM,
        "pages": [_page(n, image, lines) for n, (image, lines) in enumerate(zip(images, page_text), start=1)],
    }


def _page(number, image, lines):
    """One recorded page. Lines read live know where they are on the page (part_names.OcrLine.box); their boxes
    are kept, so recorded mode weighs text by its place on the page just as live mode does."""
    page = {"page": number, "image_sha256": ocr_vision.image_key(image), "text": "\n".join(lines)}
    boxes = [getattr(line, "box", None) for line in lines]
    if boxes and None not in boxes:
        page["boxes"] = [[round(v, 4) for v in box] for box in boxes]
    return page


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("pdf")
    parser.add_argument("--from-saved", help="a <score>.vision.json written by compare_ocr.py --save")
    parser.add_argument("--out", default=ocr_vision.RECORDINGS_DIR)
    args = parser.parse_args(argv)
    page_text = None
    if args.from_saved:
        with open(args.from_saved, encoding="utf-8") as f:
            page_text = json.load(f)["page_text"]
    recording = record(args.pdf, page_text)
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, os.path.splitext(os.path.basename(args.pdf))[0] + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(recording, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"{path}: {len(recording['pages'])} pages")


if __name__ == "__main__":
    main()
