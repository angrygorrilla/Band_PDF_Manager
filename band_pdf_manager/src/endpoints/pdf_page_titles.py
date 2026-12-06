import fitz
import helpers
from PIL import Image
import numpy as np
import re
import itertools
from PyPDF2 import PdfWriter, PdfReader
import os
import time
import logging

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
    with fitz.open(pdf_file) as doc:
        page_text=[image_to_text(image) for image in itertools.islice(pdf_to_image(doc),max_pages)]
    logging.getLogger(__name__).debug("OCR text per page:\n%s", "\n".join(str(item) for item in page_text))


    return assign_instruments(text_to_instrument(page_text))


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
#a trailing "s" (plurals) or a digit straight after ("Horn2") is still allowed
_instrument_patterns=[(instrument,re.compile(r'(?<![a-z])'+re.escape(instrument)+r's?(?![a-z])'))
                      for instrument in helpers.all_instruments]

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




