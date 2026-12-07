"""Read one score with EasyOCR and with Google Cloud Vision, and show where the proposed splits differ.

Plan step G0 in GCP_SERVERLESS_PLAN.md. Run from band_pdf_manager/:

    ..\\.venv\\Scripts\\python tools\\compare_ocr.py "path\\to\\score.pdf"
    ..\\.venv\\Scripts\\python tools\\compare_ocr.py score.pdf --max-pages 10 --save results\\

Vision needs credentials: `gcloud auth application-default login`, then
`gcloud auth application-default set-quota-project <project id>`. Each page counts as one Vision unit;
the first 1,000 a month are free.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

import pdf_page_titles as ppt  # noqa: E402

ENGINES = ("easyocr", "vision")


def part_per_page(proposal):
    """The proposed part name for each page, eg. ["Unlabelled pages", "Tuba", "Tuba", ...]."""
    names = [None] * proposal["page_count"]
    for seg in proposal["segments"]:
        for page in range(seg["first"], seg["last"] + 1):
            names[page - 1] = seg["name"] + (" (not saved)" if seg["skip"] else "")
    return names


def differences(proposals):
    """[(page, {engine: part}), ...] for every page the engines put in different parts."""
    per_engine = {engine: part_per_page(p) for engine, p in proposals.items()}
    pages = max(len(names) for names in per_engine.values())
    diffs = []
    for index in range(pages):
        parts = {engine: names[index] if index < len(names) else None for engine, names in per_engine.items()}
        if len(set(parts.values())) > 1:
            diffs.append((index + 1, parts))
    return diffs


def summary(proposal):
    return [f"{seg['name']}{' (not saved)' if seg['skip'] else ''}: "
            f"{seg['first'] if seg['first'] == seg['last'] else str(seg['first']) + '-' + str(seg['last'])}"
            for seg in proposal["segments"]]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("pdf")
    parser.add_argument("--max-pages", type=int, default=None)
    parser.add_argument("--engines", default=",".join(ENGINES), help="comma-separated: easyocr,vision")
    parser.add_argument("--save", help="folder to write each engine's raw text and proposal to, as JSON")
    parser.add_argument("--reuse", action="store_true",
                        help="use an engine's text already saved in the --save folder instead of reading again")
    args = parser.parse_args(argv)
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    name = os.path.splitext(os.path.basename(args.pdf))[0]

    def saved_path(engine):
        return os.path.join(args.save, f"{name}.{engine}.json")

    texts, proposals, seconds = {}, {}, {}
    for engine in engines:
        if args.reuse and args.save and os.path.isfile(saved_path(engine)):
            with open(saved_path(engine), encoding="utf-8") as f:
                saved = json.load(f)
            texts[engine], seconds[engine] = saved["page_text"], saved["seconds"]
        else:
            start = time.perf_counter()
            texts[engine] = ppt.read_pages(args.pdf, max_pages=args.max_pages, engine=engine)
            seconds[engine] = time.perf_counter() - start
        proposals[engine] = ppt.propose_split(texts[engine])

    print(f"{os.path.basename(args.pdf)}: {proposals[engines[0]]['page_count']} pages\n")
    for engine in engines:
        print(f"== {engine}: {seconds[engine]:.1f} s ==")
        for line in summary(proposals[engine]):
            print("  " + line)
        print()

    if len(engines) > 1:
        diffs = differences(proposals)
        if not diffs:
            print("Same proposal from every engine.")
        else:
            print(f"{len(diffs)} page(s) put in different parts:")
            for page, parts in diffs:
                print(f"  page {page}: " + "; ".join(f"{e} -> {parts[e]}" for e in engines))
                for engine in engines:
                    lines = proposals[engine]["ocr_text_per_page"][page - 1]
                    print(f"      {engine} read: {lines if lines else '(no instrument name)'}")

    if args.save:
        os.makedirs(args.save, exist_ok=True)
        for engine in engines:
            with open(saved_path(engine), "w", encoding="utf-8") as f:
                json.dump({"seconds": seconds[engine], "page_text": texts[engine], "proposal": proposals[engine]},
                          f, indent=1, ensure_ascii=False)
        print(f"\nRaw text saved in {args.save}")


if __name__ == "__main__":
    main()
