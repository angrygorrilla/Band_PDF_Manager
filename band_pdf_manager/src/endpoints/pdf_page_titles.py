import fitz
import copies
import part_names
import splits
from PIL import Image
import numpy as np
import re
import itertools
from PyPDF2 import PdfWriter, PdfReader
import os
import time
import logging

#OCR: Google Cloud Vision (ocr_vision.py) is the chosen way to read the pages, and the default.
#EasyOCR, below, is kept as it is as an alternate route (BPM_OCR=easyocr): it runs on this machine with no
#Google account, but needs PyTorch and is slow. It is not part of the Google Cloud deployment; see
#GCP_SERVERLESS_PLAN.md. pdf_to_image, get_reader and image_to_text are only used by this route.

#generator function that returns all the images in a pdf file in numpy array format
def pdf_to_image(pdf_file):
    
    zoom = 4
    mat = fitz.Matrix(zoom, zoom)
    for i in range(len(pdf_file)):
        page = pdf_file.load_page(i)
        pix = page.get_pixmap(matrix=mat)
        #convert image to pil then to np array
        pix = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        pix = np.array(pix)
        yield pix


#list slicer using slice objects
def select_portion(list_to_slice, slicer):
    return(list_to_slice[slicer])

#the OCR model is slow to load, so build it once and reuse it
#easyocr is imported here so the rest of this module works without torch installed
_reader = None
def get_reader():
    global _reader
    if _reader is None:
        import easyocr
        _reader = easyocr.Reader(['en'])
    return _reader

#gather the text on one image in np array format
def image_to_text(img):
    return get_reader().readtext(img, detail=0)


#collect the text from a set of pdf pages
#max_pages=None reads every page
def pdf_to_instruments(pdf_file,max_pages=None):
    #OCR one page at a time so only one rendered page is held in memory
    page_text=read_pages(pdf_file,max_pages=max_pages)
    logging.getLogger(__name__).debug("OCR text per page:\n%s", "\n".join(str(item) for item in page_text))


    return assign_instruments(text_to_instrument(page_text))


#which OCR reads the pages: "vision" (Google Cloud Vision, see ocr_vision.py; the default) or
#"easyocr" (on this machine, the alternate route). Set with the BPM_OCR environment variable
OCR_ENGINES = ("vision", "easyocr")
DEFAULT_OCR = "vision"
def ocr_engine():
    engine = os.environ.get("BPM_OCR", DEFAULT_OCR).strip().lower()
    if engine not in OCR_ENGINES:
        raise ValueError(f"BPM_OCR must be one of {', '.join(OCR_ENGINES)}, not {engine!r}")
    return engine


#OCR every page of a score and return the text found on each page, as a list of lines per page
#if pages_dir is given, also save a small PNG of each page there as <page number>.png (from 1),
#so the librarian can see the pages while checking the split
#engine overrides BPM_OCR; easyocr reads one page at a time, so only one big rendered page is in memory
PREVIEW_ZOOM = 1
def _save_previews(doc, pages_dir, count):
    preview = fitz.Matrix(PREVIEW_ZOOM, PREVIEW_ZOOM)
    for index in range(count):
        doc.load_page(index).get_pixmap(matrix=preview).save(os.path.join(pages_dir, f"{index + 1}.png"))


#save the page images read_pages would, without reading any text
def save_page_images(pdf_file, pages_dir):
    os.makedirs(pages_dir, exist_ok=True)
    with fitz.open(pdf_file) as doc:
        _save_previews(doc, pages_dir, len(doc))


def read_pages(pdf_file, pages_dir=None, max_pages=None, engine=None):
    engine = engine or ocr_engine()
    if pages_dir is not None:
        os.makedirs(pages_dir, exist_ok=True)
    with fitz.open(pdf_file) as doc:
        count = len(doc) if max_pages is None else min(len(doc), max_pages)
        if pages_dir is not None:
            _save_previews(doc, pages_dir, count)
        if engine == "vision":
            import ocr_vision
            return ocr_vision.read_pdf_pages(doc, count)
        return [image_to_text(image) for image in itertools.islice(pdf_to_image(doc), count)]


UNLABELLED_NAME = "Unlabelled pages"
CONDUCTOR_NAME = "Conductor"

#turn the OCR text of each page into a proposed split for the librarian to check
#returns {"page_count", "segments", "ocr_text_per_page"}, and "conductor_pages" if there are any:
#  segments cover every page once, in order; pages are numbered from 1
#  each run of pages with the same part is one segment: the same instrument (family and type, eg. "Bass
#  Clarinet"), key, clef and part number, eg. "Trumpet 2", "Horn in E♭", "Euphonium T.C." (see part_names.py);
#  conductor and full-score pages become "Conductor";
#  a page's instrument is the one named where part names are printed: text at the top of the page (top left
#  most of all) counts more than text lower down, and cues in the body of the page don't count
#  an instrument whose pages are not next to each other gets several segments with the same name
#  (merged into one file on save)
#  when an instrument has several parts, all are numbered ("Trumpet 1", "Trumpet 2", never "Trumpet")
#  leading pages with no instrument become "Unlabelled pages", not saved unless the librarian says so
#  ocr_text_per_page holds the lines on each page that named an instrument, to show why
#  conductor_pages are the pages that say they are a conductor or full-score page, so the review screen can name a
#  part started at one
#with pdf_file, the extra copies of a part each get a segment of their own, with "copy": True (see copies.py), and
#"listed" is how many copies the publisher's list gives: {"page": where it is, "counts": {part name: number}}, if it has one
def propose_split(page_texts, pdf_file=None):
    pages = [part_names.Page(lines) for lines in page_texts]
    segments = []
    conductor_pages = []
    for index, page in enumerate(pages):
        before = segments[-1] if segments else None
        instrument, starts = page_instrument(page, page_texts[index], before["instrument"] if before else None)
        reading = {"key": None, "clef": None, "number": None}
        if starts and instrument is CONDUCTOR:
            conductor_pages.append(index + 1)
        if starts and instrument is not CONDUCTOR:
            #only a page naming just this instrument can start a new numbered part
            parts_before = len({s["number"] for s in segments if s["instrument"] is instrument and s["number"]})
            reading = page.read(instrument, parts_before)
            #a treble clef part says so; one named at the top that doesn't is in bass clef
            if instrument.clefs and reading["clef"] is None and page.top_instruments()[1] > part_names.FOOTER:
                reading["clef"] = part_names.DEFAULT_CLEF
        if before and before["instrument"] is instrument and not _differs(instrument, reading, before):
            before["last"] = index + 1   # the same part goes on
        else:
            segments.append({"instrument": instrument, **reading, "first": index + 1, "last": index + 1})

    parts = [(s["instrument"], s["key"], s["clef"], s["number"]) for s in segments
             if s["instrument"] not in (None, CONDUCTOR)]
    names = iter(part_names.qualified_names(parts))
    proposal = [{
        "name": UNLABELLED_NAME if s["instrument"] is None else
                CONDUCTOR_NAME if s["instrument"] is CONDUCTOR else next(names),
        "first": s["first"],
        "last": s["last"],
        "skip": s["instrument"] is None,
    } for s in segments]
    #when an instrument has several parts, every one is numbered: "Trumpet" and "Trumpet 2" -> "Trumpet 1"
    distinct = list(dict.fromkeys(seg["name"] for seg in proposal if not seg["skip"]))
    numbered = dict(zip(distinct, splits.number_parts(distinct)))
    for seg in proposal:
        seg["name"] = numbered.get(seg["name"], seg["name"])

    listed = None
    if pdf_file is not None:
        try:
            proposal, listed = _find_copies(pdf_file, page_texts, segments, proposal)
        except Exception:
            logging.getLogger(__name__).exception("could not look for copies of parts; showing the split without them")

    ocr_text_per_page = []
    for page, lines in zip(pages, page_texts):
        shown = []
        wanted = set(page.context_lines())
        for i, text in enumerate(lines):
            if (i in wanted or _conductor_words.search(text.lower())) and str(text) not in shown:
                shown.append(str(text))
        ocr_text_per_page.append(shown)
    return {"page_count": len(page_texts), "segments": proposal, "ocr_text_per_page": ocr_text_per_page,
            **({"conductor_pages": conductor_pages} if conductor_pages else {}), **({"listed": listed} if listed else {})}


#the proposal with the copies of each part marked, and the publisher's list as propose_split returns it
#readings are the segments as they were read, one for each in the proposal
def _find_copies(pdf_file, page_texts, readings, proposal):
    found = copies.listed_copies(page_texts)
    counts = {}
    for reading, seg in zip(readings, proposal):
        if reading["instrument"] not in (None, CONDUCTOR):
            number = part_names.parse_name(seg["name"])["number"]
            count = copies.listed_count(found, reading["instrument"], reading["key"], reading["clef"], number)
            if count:
                counts[seg["name"]] = count
    with fitz.open(pdf_file) as doc:
        marked = copies.mark(proposal, counts, page_texts, copies.Pictures(doc))
    return marked, {"page": found["page"], "counts": counts} if counts else None


#a page's part differs from the part before it when it gives a different key, clef or part number
def _differs(instrument, reading, before):
    if instrument in (None, CONDUCTOR):
        return False
    return ((reading["number"] is not None and reading["number"] != before["number"])
            or (reading["key"] is not None and part_names.effective_key(instrument, reading["key"])
                != part_names.effective_key(instrument, before["key"]))
            or (reading["clef"] is not None and part_names.effective_clef(instrument, reading["clef"])
                != part_names.effective_clef(instrument, before["clef"])))


#the instrument of one page, and whether the page itself names it (True) or carries on from the page before
#(False): a conductor or full-score page is CONDUCTOR; a page naming exactly one instrument at the top is that
#instrument. A page naming none, or several, carries on with the part before it, and so does a page naming
#another instrument only in its footer
def page_instrument(page, lines, previous):
    if is_conductor_page(lines) or is_full_score_page(page, lines):
        return CONDUCTOR, True
    top, weight = page.top_instruments()
    if len(top) == 1 and (weight > part_names.FOOTER or previous in (None, top[0])):
        return top[0], True
    return previous, False


#the part number of an instrument named on a page, as text ("2", "1 & 2" or "Solo"), or None if none is given
#instrument is a name such as "trumpet"; parts_before: how many numbered parts of this instrument the score
#has before this page
def part_number(instrument, page, parts_before=0):
    if instrument == CONDUCTOR_ID:
        return None
    return part_names.Page(page).read(part_names.instrument_named(instrument), parts_before)["number"]


#conductor parts and full-score pages: a page saying "Conductor" or "Full Score", or one with the short
#staff labels of a full score down the side ("Fl.", "Cl. 1-2", "A. Sx.", "Tpt. 1-2", "B. Dr.").
#These pages name many instruments, or only one in full (eg. "Tuba"), so without this they are taken
#for that instrument's part
CONDUCTOR_ID = "conductor"
CONDUCTOR = part_names.Instrument(CONDUCTOR_NAME, CONDUCTOR_NAME, None, False, [])
_conductor_words = re.compile(r"(?<![a-z])(conductor|full score|condensed score)(?![a-z])")
#the short staff labels, and the instrument each stands for
_staff_abbreviations = {
    label: instrument for instrument, labels in {
        "flute": "fl fi", "piccolo": "picc pic", "oboe": "ob", "bassoon": "bsn bn", "clarinet": "cl",
        "bass clarinet": "bcl", "alto clarinet": "acl", "saxophone": "sx sax", "alto saxophone": "asx asax",
        "tenor saxophone": "tsx tsax", "baritone saxophone": "bsx bsax barsx", "trumpet": "lr tpt tp",
        "cornet": "cor cnt", "horn": "hn hrn", "mellophone": "mell", "trombone": "tbn trb", "bass trombone": "btbn",
        "euphonium": "euph", "baritone": "bar", "tuba": "tba tu", "low brass": "lb", "electric bass": "eb",
        "percussion": "perc", "timpani": "timp tmp", "mallets": "mal mall", "glockenspiel": "glk",
        "xylophone": "xyl", "snare drum": "sdr sd", "bass drum": "bdr bd", "tenor drums": "tdr", "cymbals": "cym",
        "piano": "pno", "guitar": "gtr", "violin": "vln", "viola": "vla", "cello": "vc", "double bass": "db",
    }.items() for label in labels.split()
}
STAFF_LABELS_FOR_A_SCORE = 4

#the short staff label a line of text is ("Cl. 1-2" -> "cl"), or None
def _staff_label(text):
    text = text.strip().lower()
    if "." not in text or len(text) > 14:
        return None
    label = re.sub(r"[\s.\d\-&]", "", text)
    return label if label in _staff_abbreviations else None


def is_conductor_page(page):
    if any(_conductor_words.search(text.lower()) for text in page):
        return True
    labels = {_staff_label(text) for text in page} - {None}
    return len(labels) >= STAFF_LABELS_FOR_A_SCORE


#a full-score page with the instruments' names in full down the side ("Flute", "B> Clarinet 1-2", "Tuba", ...):
#each is a line of its own, as a part's name is, so the first of them could otherwise be taken for the part
#some scores mix them with short labels ("Flute", "Cl. 1-2", "Trumpet", "Tbn."): those count too, once at least two
#names are given in full, so that a part with cues in it ("Fl.", "Ob.", "Cl.") stays a part
NAMES_IN_A_MIXED_SCORE = 2
STAFF_LABEL_EDGE = 0.2   # staff labels start in the left fifth of the page; cues can be anywhere

def is_full_score_page(page, lines):
    named = {m.instrument.id for m in page.mentions if m.heading and not m.aside}
    if len(named) >= NAMES_IN_A_MIXED_SCORE:
        for line in lines:
            box = getattr(line, "box", None)
            label = _staff_label(line) if box is None or box[0] < STAFF_LABEL_EDGE else None
            if label:
                named.add(_staff_abbreviations[label])   # "Fl." beside "Flute" is one instrument, not two
    return len(named) >= STAFF_LABELS_FOR_A_SCORE


#pick one instrument for each page
#a page naming exactly one instrument starts that instrument's part
#a page naming none or several (eg. a full score page) continues the previous part
def assign_instruments(page_instrument_references):
    instruments=[]
    prev_instrument=''
    for page in page_instrument_references:
        if len(page)==1:
            prev_instrument=page[0]
        instruments.append(prev_instrument)
    return instruments


#find the instruments named in one piece of text, as lower-case names ("bass clarinet", "horn")
#each name must stand alone, not be part of a longer word ("horn" in "flugelhorn"); when names overlap
#("bass clarinet" contains "clarinet") only the longest is kept. See instruments.json for the names
def instruments_in_text(text):
    return [instrument.id for instrument in part_names.Page([text]).instruments()]


#the instruments named at the top of each page (see part_names.Page.top_instruments), as lower-case names
#takes a list of lists of text; returns a list of lists of names, each listed once per page
def text_to_instrument(page_text):
    return [[instrument.id for instrument in part_names.Page(page).top_instruments()[0]] for page in page_text]


#get all indexes of the given item in a list
def get_indices(element, mylist):
    indices = []
    for i in range(len(mylist)):
        if mylist[i] == element:
            indices.append(i)
    return indices
def flatten(input_list):
    return([
    x
    for xs in input_list
    for x in xs
])

#turn a list of pages with elements into the pages for each instrument
#instrument list is a 1-d array of 1 instrument on each page
#returns the instruments in the order they first appear, and for each one the list of its page indexes
#only that instrument's own pages are included, even if its pages are not next to each other
def instrument_pages_to_slices(instrument_list):
    pages_by_instrument={}
    for index,instrument in enumerate(instrument_list):
        pages_by_instrument.setdefault(instrument,[]).append(index)
    instruments=list(pages_by_instrument)
    slices=[pages_by_instrument[instrument] for instrument in instruments]
    return(instruments,slices)
    
    
    

#makes pdfs from lists of page indexes
#slices are the page indexes for each instrument
#instruments are the instruments for each slice
#pdf is the entire sheet score

#note-  fitz and pdfreader disagree on formats - this function only works with pdfreader

#out_dir is where the per-instrument pdfs are written - defaults to a folder named after the pdf
#returns the paths of the pdfs it wrote
#titles, if given, are the names of the parts: each pdf gets a bookmark with its name
def pdf_splitter(slices,instruments,pdf,out_dir=None,titles=None):
    doc = PdfReader(pdf)
    name=os.path.splitext(os.path.basename(pdf))[0]
    if out_dir is None:
        out_dir=os.path.splitext(pdf)[0]
    os.makedirs(out_dir,exist_ok=True)
    written=[]

    for index,page_indexes in enumerate(slices):
        output = PdfWriter()
        for i in page_indexes:
            output.add_page(doc.pages[i])
        if titles is not None:
            output.add_outline_item(titles[index], 0)
        out_path=os.path.join(out_dir,f"{name}_{instruments[index]}.pdf")
        with open(out_path, "wb") as outputStream:
            output.write(outputStream)
        written.append(out_path)
    return written

#split a score into one pdf per instrument
#returns (instrument, path) pairs in the order the instruments first appear
#instrument is '' for pages before any instrument is named
def split_score(pdf_file_name,out_dir=None):
    instrument_list=(pdf_to_instruments(pdf_file_name))
    instruments,slices=instrument_pages_to_slices(instrument_list)
    #note-  fitz and pdfreader disagree on formats - this function only works with pdfreader
    return list(zip(instruments,pdf_splitter(slices,instruments,pdf_file_name,out_dir)))

def end_to_end_pdf(pdf_file_name,out_dir=None):
    return [path for _,path in split_score(pdf_file_name,out_dir)]



def test():
    text = [['Written in 2019 for the University of Wisconsin Stevens Point bands, Michael S Butler; director:', 'Dedicated to Donald E. Greene and in celebration of the 12Sth anniversary of UWSP', 'Trumpet in Bb 1', 'RIVER OF STARS', 'Barbara York', 'Allegro', '2', '72', '(to open)', '(solo)', '10', 'mute', 'm', 'Allegretto marcato', '112', 'Meno mosso', '24', '2', 'poco rit.', '3', '29', 'open', 'mp', '43', '55', '65', '73', 'Copyright 0 2019 Cimarron Music Press. All Rights Reserved.', 'www.CimarronMusiccom'],
     ['81', 'm', 'molto rit', '93', '=', '60', '167', '175', '101', '183', '76', '109', 'my]', 'rit.', '119| Allegro', '120', '(to mute)', '2', '/191', '60', 'm', '130', 'poco rit.', '96', '(solo)', 'mute', 'mp', 'poco meno mosso', '= 80', '98', '199|', '2091', '35', '(to open)', '138]', '= 76', 'rit', '3', '5', '218/', '148|', '=', '112', 'open', '158]', '(to mute)', 'mute', '6', 'm', 'mp', 'Trumpet in Bb 1 - 2', 'Trumpet in Bb 1 - 3'],
['Written in 2019 for the University of Wisconsin Stevens Point bands, Michael S Butler; director:', 'Dedicated to Donald E. Greene and in celebration of the 12Sth anniversary of UWSP', 'Trumpet in Bb 1', 'RIVER OF STARS', 'Barbara York', 'Allegro', '2', '72', '(to open)', '(solo)', '10', 'mute', 'm', 'Allegretto marcato', '112', 'Meno mosso', '24', '2', 'poco rit.', '3', '29', 'open', 'mp', '43', '55', '65', '73', 'Copyright 0 2019 Cimarron Music Press. All Rights Reserved.', 'www.CimarronMusiccom']]
    pdf_file_name='Hands of Mercy - Low Brass.pdf'    
    instrument_list=(pdf_to_instruments(pdf_file_name))
    instruments,slices=instrument_pages_to_slices(instrument_list)
    #note-  fitz and pdfreader disagree on formats - this function only works with pdfreader
    doc = PdfReader('Hands of Mercy - Low Brass.pdf')
    pdf_splitter(slices,instruments,pdf_file_name)

if __name__=='__main__':
    test()




