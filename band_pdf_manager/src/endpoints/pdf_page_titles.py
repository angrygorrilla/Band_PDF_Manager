import fitz
import helpers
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
def read_pages(pdf_file, pages_dir=None, max_pages=None, engine=None):
    engine = engine or ocr_engine()
    if pages_dir is not None:
        os.makedirs(pages_dir, exist_ok=True)
    preview = fitz.Matrix(PREVIEW_ZOOM, PREVIEW_ZOOM)
    with fitz.open(pdf_file) as doc:
        count = len(doc) if max_pages is None else min(len(doc), max_pages)
        if pages_dir is not None:
            for index in range(count):
                doc.load_page(index).get_pixmap(matrix=preview).save(os.path.join(pages_dir, f"{index + 1}.png"))
        if engine == "vision":
            import ocr_vision
            return ocr_vision.read_pdf_pages(doc, count)
        return [image_to_text(image) for image in itertools.islice(pdf_to_image(doc), count)]


UNLABELLED_NAME = "Unlabelled pages"

#turn the OCR text of each page into a proposed split for the librarian to check
#returns {"page_count", "segments", "ocr_text_per_page"}:
#  segments cover every page once, in order; pages are numbered from 1
#  each run of pages with the same instrument and part number is one segment, eg. "Trumpet 2";
#  an instrument whose pages are not next to each other gets several segments with the same name
#  (merged into one file on save)
#  when an instrument has several parts, all are numbered ("Trumpet 1", "Trumpet 2", never "Trumpet")
#  leading pages with no instrument become "Unlabelled pages", not saved unless the librarian says so
#  ocr_text_per_page holds the lines on each page that named an instrument, to show why
def propose_split(page_texts):
    references = text_to_instrument(page_texts)
    instruments = assign_instruments(references)
    segments = []
    for index, instrument in enumerate(instruments):
        page = index + 1
        #only a page naming just this instrument can start a new numbered part;
        #other pages carry on with the part before them
        number = part_number(instrument, page_texts[index]) if references[index] == [instrument] else None
        if number is None and segments and segments[-1]["instrument"] == instrument:
            number = segments[-1]["number"]
        if segments and (segments[-1]["instrument"], segments[-1]["number"]) == (instrument, number):
            segments[-1]["last"] = page
        else:
            segments.append({"instrument": instrument, "number": number, "first": page, "last": page})
    proposal = [{
        "name": part_title(seg["instrument"], seg["number"]),
        "first": seg["first"],
        "last": seg["last"],
        "skip": not seg["instrument"],
    } for seg in segments]
    #when an instrument has several parts, every one is numbered: "Trumpet" and "Trumpet 2" -> "Trumpet 1"
    names = list(dict.fromkeys(seg["name"] for seg in proposal if not seg["skip"]))
    numbered = dict(zip(names, splits.number_parts(names)))
    for seg in proposal:
        seg["name"] = numbered.get(seg["name"], seg["name"])

    ocr_text_per_page = []
    for page in page_texts:
        lines = []
        for text in page:
            if instruments_in_text(text) and text not in lines:
                lines.append(text)
        ocr_text_per_page.append(lines)
    return {"page_count": len(page_texts), "segments": proposal, "ocr_text_per_page": ocr_text_per_page}


def part_title(instrument, number):
    if not instrument:
        return UNLABELLED_NAME
    return instrument.title() + (f" {number}" if number else "")


#a part number written straight after the instrument's name and any key:
#"Trumpet in Bb 2", "Horn 3", "Horn2", "Trombone II"
#in "Trumpet 1 - 2" the 2 after the dash is a page number, so only the number before it counts
#"optional" or "opt." may come before the number: "Electric Bass (optional) 1"
_part_number = re.compile(r"\s*(?:in\s+[a-g](?:b|#|♭|♯)?\s*)?(?:[(\[]?\s*opt(?:ional)?\.?\s*[)\]]?\s*)?(\d{1,2}|iv|i{1,3})\b")
_roman = {"i": "1", "ii": "2", "iii": "3", "iv": "4"}

#the part number of an instrument named on a page, as text ("2"), or None if no number is given
def part_number(instrument, page):
    pattern = _instrument_pattern[instrument]
    for text in page:
        text = text.lower()
        for match in pattern.finditer(text):
            number = _part_number.match(text, match.end())
            if number:
                value = _roman.get(number.group(1)) or str(int(number.group(1)))
                if value != "0":
                    return value
    return None


#pick one instrument for each page
#a page naming exactly one instrument starts that instrument's part
#a page naming none or several (eg. a full score page) continues the previous part
def assign_instruments(page_instrument_references):
    instruments=[]
    prev_instrument=''
    for page in page_instrument_references:
        #number of instrument references on each page is the length of the page here
        if len(page)==1:
            instruments.append(page[0])
            prev_instrument=page[0]
        elif (len(page)==0):
            instruments.append(prev_instrument)
        elif len(page)>1:
            instruments.append(prev_instrument)
    
    
    return instruments


#return the instrument from each page of text
#takes a list of lists as input
#outputs a list of lists for each instrument referenced on each page
#each instrument name must stand alone: not part of a longer word ("horn" in "flugelhorn")
#a digit straight after ("Horn2") is still allowed
#singular and plural both match: "horns", "basses", and "cymbal" for "cymbals"
def name_pattern(instrument):
    stem=instrument[:-1] if instrument.endswith('s') and not instrument.endswith('ss') else instrument
    return re.compile(r'(?<![a-z])'+re.escape(stem)+r'(?:e?s)?(?![a-z])')

_instrument_patterns=[(instrument,name_pattern(instrument)) for instrument in helpers.all_instruments]
_instrument_pattern=dict(_instrument_patterns)

#find the instruments named in one piece of text
#when names overlap ("bass clarinet" contains "clarinet") only the longest is kept
def instruments_in_text(text):
    text=text.lower()
    matches=[(m.start(),m.end(),instrument)
             for instrument,pattern in _instrument_patterns
             for m in pattern.finditer(text)]
    found=[]
    for start,end,instrument in matches:
        inside_longer=any(s<=start and end<=e and (e-s)>(end-start) for s,e,_ in matches)
        if not inside_longer and instrument not in found:
            found.append(instrument)
    return found

#eventually:
    #use the text match so that we have the instrument part # (eg trumpet 2)
    #strip any number after a dash or slash - this keeps page numbering consistant:
    #ie. trumpet 2-2 is the second page of trumpet 2 music, not a seperate instrument
    #do not include periods in this list - Euphonium T.C and Euphonium B.C are seperate instruments
def text_to_instrument(page_text):
    page_instrument_references=[]
    for page in page_text:
        #each instrument is listed once per page, even if its name appears in a header and a footer
        on_page=[]
        for text in page:
            for instrument in instruments_in_text(text):
                if instrument not in on_page:
                    on_page.append(instrument)
        page_instrument_references.append(on_page)
    return (page_instrument_references)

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
def pdf_splitter(slices,instruments,pdf,out_dir=None):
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




