import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "../useApi";
import { useMediaQuery } from "../useMediaQuery";
import {
  canBeCopy,
  cleanTitle,
  copiesUnlike,
  copyNumbers,
  driveFileName,
  folderInstrument,
  folderNames,
  formatPages,
  fromProposal,
  CONDUCTOR_NAME,
  guessPartName,
  instrumentOf,
  isChanged,
  joinWithNext,
  moveBoundary,
  nameKey,
  previewFiles,
  rename,
  segmentColours,
  setCopy,
  setFolder,
  setSkip,
  skippedPages,
  splitAt,
  TITLE_MAX,
  toRequest,
  validate,
} from "../splitModel";
import { checkFolderName } from "../folderMatch";
import { missingParts } from "../scoreOrder";
import "./ReviewSplit.css";

// Every page row is the same height: ROW_HEIGHT, or taller if a part's card needs more room (see ScorePages).
// On a phone each row is only as tall as it needs to be, and at least PHONE_ROW_HEIGHT.
export const ROW_HEIGHT = 168;
const PHONE_ROW_HEIGHT = 116;
// a phone, upright or on its side; the same query as the phone rules in ReviewSplit.css
const PHONE = "(max-width: 640px), (max-height: 500px) and (pointer: coarse)";
const ROW_PADDING = 16; // a page row's padding, top and bottom together
const DOT_Y = 36; // where a part's dot sits, from the top of its first page's row

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function unique(lists) {
  return [...new Set(lists.flat())];
}

// "Trumpet 2" -> "Trumpet": the instrument a numbered part name is for
const baseName = (name) => instrumentOf(name).instrument;

// The screen where the librarian checks and adjusts how OCR split the score, then saves it to Drive.
// onClose() goes back without saving; onSaved(job) and onCancelled(job) get the job as the API returned it.
const ReviewSplit = ({ jobId, onClose, onSaved, onCancelled }) => {
  const api = useApi();
  const [data, setData] = useState(null); // GET /jobs/<id>/split
  const [loadError, setLoadError] = useState(null);
  const [original, setOriginal] = useState([]);
  const [segments, setSegments] = useState([]);
  const [typedTitle, setTypedTitle] = useState(""); // the piece's name, as typed
  const [flat, setFlat] = useState(false); // save every file in the piece's folder, with no folders in it
  const [selected, setSelected] = useState(0);
  const [serverProblems, setServerProblems] = useState([]);
  const [busy, setBusy] = useState(null); // "saving" | "cancelling" | null
  const [actionError, setActionError] = useState(null);

  useEffect(() => {
    let stopped = false;
    api.json(`/jobs/${jobId}/split`).then(
      (body) => {
        if (stopped) return;
        const proposal = fromProposal(body.proposed_split.segments);
        setData(body);
        setOriginal(proposal);
        setSegments(proposal);
        setTypedTitle(body.job.title);
        setFlat(!!body.proposed_split.flat);
      },
      (error) => !stopped && setLoadError(error.message),
    );
    return () => {
      stopped = true;
    };
  }, [api, jobId]);

  // page images are fetched with the token and shown from object URLs, each once, and freed on close
  const images = useRef(new Map());
  useEffect(() => {
    const cache = images.current;
    return () => {
      for (const promise of cache.values()) promise.then((url) => URL.revokeObjectURL(url), () => {});
      cache.clear();
    };
  }, [jobId]);
  const loadImage = useCallback(
    (page) => {
      if (!images.current.has(page)) {
        const promise = api.blob(`/jobs/${jobId}/pages/${page}.png`).then((blob) => URL.createObjectURL(blob));
        promise.catch(() => images.current.delete(page)); // so "Try again" fetches it again
        images.current.set(page, promise);
      }
      return images.current.get(page);
    },
    [api, jobId],
  );

  const clearErrors = useCallback(() => {
    setServerProblems([]);
    setActionError(null);
  }, []);
  const edit = useCallback((change) => {
    setSegments((prev) => change(prev));
    clearErrors();
  }, [clearErrors]);

  const wasTitled = data?.job.title ?? "";
  const wasFlat = !!data?.proposed_split.flat;
  // a name left as it was is not tidied, so opening the screen never renames anything
  const title = typedTitle === wasTitled ? wasTitled : cleanTitle(typedTitle);
  const renamed = title !== wasTitled;
  const changed = isChanged(segments, original) || renamed || flat !== wasFlat;
  // warn before closing the tab with unsaved changes
  useEffect(() => {
    if (!changed || busy) return;
    const warn = (e) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [changed, busy]);

  const ocr = data?.ocr_text_per_page ?? [];
  const conductorPages = data?.conductor_pages ?? [];
  const pageCount = data?.page_count ?? 0;
  const colours = useMemo(() => segmentColours(segments), [segments]);
  const sections = !!data?.proposed_split.sections; // false only for a score saved before there were section folders
  const files = useMemo(() => previewFiles(segments, flat, sections), [segments, flat, sections]);
  const folders = useMemo(() => folderNames(files), [files]);
  const copies = useMemo(() => copyNumbers(segments), [segments]);
  const missing = useMemo(() => missingParts(files.map((f) => f.name)), [files]);
  const notSaved = useMemo(() => skippedPages(segments), [segments]);
  const problems = useMemo(() => [
    ...(title ? [] : [{ segment: null, message: "Give the piece a name." }]), ...validate(segments), ...serverProblems,
  ], [title, segments, serverProblems]);
  const current = Math.min(selected, segments.length - 1);

  if (loadError) {
    return (
      <section className="review">
        <p role="alert">❌ {loadError}</p>
        <button onClick={onClose}>Back to my scores</button>
      </section>
    );
  }
  if (!data) return <section className="review"><p>⏳ Loading the pages…</p></section>;

  const shownTitle = title || wasTitled; // while the box is empty
  const { source, listed } = data.proposed_split;
  const hasCopies = files.some((f) => f.copies > 1);
  const unlike = copiesUnlike(listed, files);
  const fromBookmarks = source === "bookmarks";
  const replaces = !!data.job.replaces; // a saved score, opened again
  // Trumpet 1 and Trumpet 2 are one instrument, and so are Horn in F and Horn in E♭
  const instruments = new Set(original.filter((s) => !s.skip).map((s) => nameKey(folderInstrument(s.name)))).size;

  // split part `index` so a new part starts at `page`. The new part is named from what OCR read on
  // that page if it gives a part number ("Trumpet in Bb 2" -> "Trumpet 2"); if so, and the old part is
  // still called just "Trumpet", it is numbered from its own first page too ("Trumpet 1"). A page the server read as a
  // full score starts a part called "Conductor".
  const splitPart = (index, page) => {
    const seg = segments[index];
    const base = baseName(seg.name);
    // numbered parts of this instrument in the first `count` parts (a 9 is a part only after 8 of them)
    const numberedParts = (count) => new Set(segments.slice(0, count)
      .filter((s) => !s.skip && baseName(s.name).toLowerCase() === base.toLowerCase() && s.name !== baseName(s.name))
      .map((s) => nameKey(s.name))).size;
    const isScore = conductorPages.includes(page);
    const guess = isScore ? CONDUCTOR_NAME : guessPartName(base, ocr[page - 1], numberedParts(index + 1));
    const newName = guess !== seg.name ? guess : "";
    const oldName = guessPartName(base, ocr[seg.first - 1], numberedParts(index));
    edit((prev) => {
      const next = splitAt(prev, page, newName);
      return newName && !isScore && seg.name === base && oldName !== base && nameKey(oldName) !== nameKey(newName)
        ? rename(next, index, oldName)
        : next;
    });
    setSelected(index + 1);
  };

  const startPartAt = (page) => splitPart(segments.findIndex((s) => s.first <= page && page <= s.last), page);

  // split part `index` in the middle
  const splitInTwo = (index) => {
    const seg = segments[index];
    splitPart(index, seg.first + Math.ceil((seg.last - seg.first + 1) / 2));
  };

  const join = (upper) => {
    edit((prev) => joinWithNext(prev, upper));
    setSelected(upper);
  };

  const close = () => {
    if (changed && !window.confirm("Leave without saving? Your changes will be lost. "
      + "The upload stays in your list, waiting for you to check it.")) return;
    onClose();
  };

  const save = async () => {
    setBusy("saving");
    setActionError(null);
    try {
      onSaved(await api.json(`/jobs/${jobId}/split`, {
        method: "PUT", body: { ...toRequest(segments), flat, ...(renamed && { title }) },
      }));
    } catch (error) {
      if (error.code === "invalid_split") setServerProblems(error.body.problems ?? []);
      setActionError(error.message);
      setBusy(null);
    }
  };

  // the split came from the PDF's bookmarks: read the pages instead. The upload goes back to being read
  const scan = async () => {
    if (changed && !window.confirm("Scan the pages? Your changes here will be lost.")) return;
    setBusy("scanning");
    setActionError(null);
    try {
      onSaved(await api.json(`/jobs/${jobId}/scan`, { method: "POST" }));
    } catch (error) {
      setActionError(error.message);
      setBusy(null);
    }
  };

  const cancel = async () => {
    if (!window.confirm(data.job.replaces
      ? "Cancel these changes? The saved score stays as it is."
      : "Cancel this upload? Nothing will be saved to Google Drive. "
        + "To split this score later, upload the PDF again.")) return;
    setBusy("cancelling");
    setActionError(null);
    try {
      onCancelled(await api.json(`/jobs/${jobId}`, { method: "DELETE" }));
    } catch (error) {
      setActionError(error.message);
      setBusy(null);
    }
  };

  const problemsFor = (index) => problems.filter((p) => p.segment === index);
  const generalProblems = problems.filter((p) => p.segment === null || p.segment >= segments.length);
  const expires = data.job.expires_at && new Date(data.job.expires_at);

  return (
    <section className="review" aria-labelledby="review-title">
      <header className="review-header">
        <button className="link-button" onClick={close}>← Back to my scores</button>
        <ol className="review-steps" aria-label="Steps">
          <li>1 · Uploaded</li>
          <li>2 · Pages read</li>
          <li aria-current="step">3 · Check the parts</li>
          <li>4 · Save to Google Drive</li>
        </ol>
      </header>
      <h2 id="review-title">{shownTitle}</h2>
      <p className="review-intro">
        {plural(pageCount, "page")}. {source === "saved" ? "You saved" : fromBookmarks ? "The PDF's bookmarks name" : "The scan found"}{" "}
        {plural(instruments, "instrument")}. Check where each part
        starts, give each part a name, then save. {replaces ? "Nothing changes" : "Nothing is"} in Google Drive until you save.
        {expires && (
          <> If nobody saves it by {expires.toLocaleDateString(undefined, { dateStyle: "medium" })},{" "}
            {replaces ? "these changes are dropped" : "this upload is removed"}.</>
        )}
      </p>

      {(fromBookmarks || source === "saved") && (
        <p className="hint">
          {fromBookmarks
            ? "The parts come from the PDF's own bookmarks, so its pages were not scanned."
            : "This is how the score was split when you last saved it."}{" "}
          <button type="button" className="link-button" onClick={scan} disabled={busy !== null}>
            {busy === "scanning" ? "Starting…" : fromBookmarks ? "Scan the pages instead" : "Scan the pages again"}
          </button>
        </p>
      )}

      <div className="review-body">
        <ScorePages
          segments={segments}
          copies={copies}
          colours={colours}
          ocr={ocr}
          scanned={!fromBookmarks}
          pageCount={pageCount}
          selected={current}
          onSelect={setSelected}
          onMove={(index, first) => edit((prev) => moveBoundary(prev, index, first))}
          onStartPart={startPartAt}
          loadImage={loadImage}
          renderPart={(i, thumbnail) => {
            const seg = segments[i];
            return (
              <PartCard
                seg={seg}
                thumbnail={thumbnail}
                index={i}
                count={segments.length}
                colour={colours[i]}
                scanned={!fromBookmarks}
                ocrLines={unique(ocr.slice(seg.first - 1, seg.last))}
                selected={i === current}
                problems={problemsFor(i)}
                copy={copies[i]}
                canCopy={canBeCopy(segments, i)}
                onCopy={(copy) => edit((prev) => setCopy(prev, i, copy))}
                onSelect={() => setSelected(i)}
                onRename={(name) => edit((prev) => rename(prev, i, name))}
                onSkip={(skip) => edit((prev) => setSkip(prev, i, skip))}
                flat={flat}
                folders={folders}
                onFolder={(folder) => edit((prev) => setFolder(prev, i, folder))}
                onSplit={() => splitInTwo(i)}
                onJoinAbove={() => join(i - 1)}
                onJoinBelow={() => join(i)}
              />
            );
          }}
        />

        <aside className="review-side">
          {/* the folder names a part's "Add to a folder" box offers */}
          <datalist id="folder-names">
            {folders.map((f) => <option key={f} value={f} />)}
          </datalist>
          <section className="panel" aria-labelledby="files-title">
            <h3 id="files-title">Files that will be saved</h3>
            <div className="piece">
              <label htmlFor="piece-name">Name of the piece</label>
              <input
                id="piece-name"
                value={typedTitle}
                maxLength={TITLE_MAX}
                aria-invalid={!title}
                aria-describedby="piece-name-hint"
                onChange={(e) => {
                  setTypedTitle(e.target.value);
                  clearErrors();
                }}
              />
              <p id="piece-name-hint" className="hint">Names the folder in Drive, and every file in it.</p>
              <label className="flat">
                <input
                  type="checkbox"
                  checked={flat}
                  onChange={(e) => {
                    setFlat(e.target.checked);
                    clearErrors();
                  }}
                />
                Put every file in one folder
              </label>
            </div>
            <p className="hint">
              In Google Drive › Band PDF Manager › {shownTitle}. Parts with the same name are joined into one file.{" "}
              {flat ? "Every part of an instrument with several is numbered."
                : `${sections ? "Each section of the band gets a folder, such as Clarinets or Low Brass."
                  : "An instrument with several parts gets a folder of its own, and every part is numbered."} To choose a
                  part's folder yourself, use Add to a folder on the part.`}
              {replaces && flat && !wasFlat && " A folder this empties stays in your Drive: delete it there."}
            </p>
            <ul className="files">
              {files.map((f) => (
                <li key={f.name.toLowerCase()}>
                  <span>{f.folder && <span className="hint">{f.folder} › </span>}{driveFileName(shownTitle, f.name)}</span>
                  <span className="hint">{formatPages(f.pages)}{f.copies > 1 && ` · ${f.copies} copies`}</span>
                </li>
              ))}
            </ul>
            <p className="hint">
              {hasCopies && "Where the score has several copies of a part, one is saved and the rest are counted. "}
              {replaces && "Parts you don't change keep their files. The old files of the others go to your Drive's trash. "}
              {notSaved.length ? `Not saved: ${formatPages(notSaved)}. ` : ""}{replaces ? "The full score stays." : "The full score is always saved too."}
            </p>
          </section>

          {missing.length > 0 && (
            <p className="hint" role="status">
              No {missing.join(", ")} found. If the score has {missing.length === 1 ? "it" : "them"}, check that
              each part starts on the right page. You can save either way.
            </p>
          )}
          {unlike.length > 0 && (
            <p className="hint" role="status">
              {hasCopies
                ? `The list of parts on page ${listed.page} gives other numbers of copies: ${unlike
                  .map((f) => `${f.name} (${f.listed} listed, ${f.found} found)`).join(", ")}.`
                : `The list of parts on page ${listed.page} gives several copies of some parts, but only one of each was found.`}
              {" "}You can save either way.
            </p>
          )}
          {generalProblems.map((p) => <p key={p.message} role="alert" className="problem">{p.message}</p>)}
          {actionError && !problems.length && <p role="alert" className="problem">{actionError}</p>}

          <button className="primary wide" onClick={save} disabled={busy !== null || problems.length > 0}>
            {busy === "saving" ? "Saving…" : `Save ${plural(files.length, "part")} to Google Drive`}
          </button>
          <div className="review-actions">
            <button
              onClick={() => {
                edit(() => original);
                setTypedTitle(wasTitled);
                setFlat(wasFlat);
              }}
              disabled={!(changed || typedTitle !== wasTitled) || busy !== null}
            >
              Undo my changes
            </button>
            <button className="danger" onClick={cancel} disabled={busy !== null}>
              {busy === "cancelling" ? "Cancelling…" : replaces ? "Cancel these changes" : "Cancel this upload"}
            </button>
          </div>
        </aside>
      </div>
    </section>
  );
};

// The score's pages, with a coloured line beside them showing which part each page goes to.
// Each part after the first has a dot at its first page: drag it, or focus it and use the arrow keys,
// to move where the part starts. A part's card (renderPart(index): its name, folder and buttons) sits in its
// first page's row. All rows are one height, enough for the tallest card. Holding the mouse over a page shows
// it big, beside its thumbnail; clicking or tapping it opens it over the whole screen.
// On a phone the card takes the row's full width with the thumbnail inside it (renderPart's second argument),
// each row has its own height, and the pages scroll with the window rather than in a box of their own.
function ScorePages({ segments, copies, colours, ocr, scanned, pageCount, selected, onSelect, onMove, onStartPart, loadImage,
  renderPart }) {
  const scroller = useRef(null);
  const content = useRef(null);
  const dragging = useRef(null); // index of the part whose dot is being dragged
  const [preview, setPreview] = useState(null); // { page, url, rect } of the page under the mouse
  const [opened, setOpened] = useState(null); // { page, url } of the page filling the screen
  const phone = useMediaQuery(PHONE);

  // the height each row's text or card needs (measured): by part id for a part's first page, else "page-<n>"
  const [heights, setHeights] = useState({});
  const onHeight = useCallback(
    (id, height) => setHeights((prev) => (prev[id] === height ? prev : { ...prev, [id]: height })),
    [],
  );
  const rowId = (page) => segments.find((s) => s.first === page)?.id ?? `page-${page}`;
  // every row is as tall as the tallest card needs, and at least ROW_HEIGHT
  const rowHeight = Math.max(ROW_HEIGHT, ...segments.map((s) => heights[s.id] ?? 0));
  const tops = [0]; // tops[i] is where page i + 1's row starts; the last one is where the pages end
  for (let page = 1; page <= pageCount; page++) {
    tops.push(tops[page - 1] + (phone ? Math.max(PHONE_ROW_HEIGHT, heights[rowId(page)] ?? 0) : rowHeight));
  }
  const rowTop = (page) => tops[page - 1];

  const showPreview = useCallback((page, url, box) => {
    if (dragging.current === null) setPreview({ page, url, rect: box.getBoundingClientRect() });
  }, []);
  const hidePreview = useCallback((page) => setPreview((p) => (p?.page === page ? null : p)), []);
  const openPage = useCallback((page, url) => {
    setPreview(null);
    setOpened({ page, url });
  }, []);
  const closePage = useCallback(() => setOpened(null), []);

  // the page whose dot would be nearest clientY; moveBoundary keeps a part's start where it can be
  const pageAt = (clientY) => {
    const y = clientY - content.current.getBoundingClientRect().top - DOT_Y;
    let page = 1;
    while (page < pageCount && y >= (rowTop(page) + rowTop(page + 1)) / 2) page++;
    return page;
  };

  const onPointerDown = (e, index) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    e.currentTarget.focus();
    dragging.current = index;
    setPreview(null);
    onSelect(index);
  };
  const onPointerMove = (e, index) => {
    if (dragging.current !== index) return;
    // scroll when dragging near the top or bottom edge (on a phone the save button covers the bottom one)
    const box = phone ? { top: 0, bottom: window.innerHeight - 60 } : scroller.current.getBoundingClientRect();
    const scrolls = phone ? window : scroller.current;
    const step = (phone ? ROW_HEIGHT : rowHeight) / 8;
    if (e.clientY < box.top + 40) scrolls.scrollBy(0, -step);
    else if (e.clientY > box.bottom - 40) scrolls.scrollBy(0, step);
    onMove(index, pageAt(e.clientY));
  };
  const onPointerUp = () => {
    dragging.current = null;
  };
  const onKeyDown = (e, index, first) => {
    const step = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    onSelect(index);
    onMove(index, first + step);
    const dot = e.currentTarget;
    requestAnimationFrame(() => dot.scrollIntoView?.({ block: "nearest" }));
  };

  const pages = Array.from({ length: pageCount }, (_, i) => i + 1);
  return (
    <section className="panel score-pages" aria-labelledby="pages-title">
      <h3 id="pages-title">Score pages and parts ({segments.length})</h3>
      <p className="hint">
        The coloured line shows which part each page goes to, and each part is named on its first page. Drag a
        dot up or down (or focus it and use the arrow keys) to move where a part starts.
        Click or tap a page to see it bigger.
      </p>
      <div
        className="pages-scroll"
        ref={scroller}
        onScroll={() => setPreview(null) /* the thumbnail moved out from under it */}
      >
        <div className="pages" ref={content} style={{ height: tops[pageCount], "--row-height": `${rowHeight}px` }}>
          {segments.map((seg, i) => {
            const top = rowTop(seg.first);
            const colour = colours[i];
            const name = seg.name.trim() || "New part";
            return (
              <div key={seg.id} className={`part-line${i === selected ? " selected" : ""}`}>
                <span className="part-tag" style={{ top: top + 4, background: colour ?? undefined }}>
                  {seg.skip ? `${name} (not saved)` : copies[i] ? `${name} (copy ${copies[i]})` : name}
                </span>
                <span
                  className={`line${seg.skip ? " skipped" : copies[i] ? " copy" : ""}`}
                  style={{
                    top: top + DOT_Y,
                    height: rowTop(seg.last + 1) - top - DOT_Y - 6,
                    borderColor: colour ?? undefined,
                  }}
                />
                {i === 0 ? (
                  <span className="dot fixed" style={{ top: top + DOT_Y, borderColor: colour ?? undefined }} />
                ) : (
                  <button
                    type="button"
                    className={`dot${seg.skip ? " skipped" : ""}`}
                    style={{ top: top + DOT_Y, borderColor: colour ?? undefined }}
                    role="slider"
                    aria-label={`Start of ${name}`}
                    aria-valuemin={segments[i - 1].first + 1}
                    aria-valuemax={seg.last}
                    aria-valuenow={seg.first}
                    aria-valuetext={`page ${seg.first}`}
                    onPointerDown={(e) => onPointerDown(e, i)}
                    onPointerMove={(e) => onPointerMove(e, i)}
                    onPointerUp={onPointerUp}
                    onPointerCancel={onPointerUp}
                    onKeyDown={(e) => onKeyDown(e, i, seg.first)}
                  />
                )}
              </div>
            );
          })}

          {pages.map((page) => {
            const index = segments.findIndex((s) => s.first <= page && page <= s.last);
            const seg = segments[index];
            const lines = ocr[page - 1] ?? [];
            const starts = seg && seg.first === page;
            const thumbnail = (
              <PageImage
                page={page}
                loadImage={loadImage}
                root={phone ? null : scroller}
                onHover={showPreview}
                onLeave={hidePreview}
                onOpen={openPage}
              />
            );
            const inCard = phone && starts;
            return (
              <div
                key={page}
                className={`page-row${starts ? " part-start" : ""}`}
                style={{ top: rowTop(page), height: rowTop(page + 1) - rowTop(page) }}
              >
                {!inCard && thumbnail}
                <MeasuredInfo id={rowId(page)} onHeight={onHeight}>
                  <strong>Page {page}</strong>
                  {starts ? renderPart(index, inCard ? thumbnail : null) : (
                    <>
                      <span className="hint">
                        {!scanned ? "" : lines.length ? `Scan read ${lines.map((l) => `“${l}”`).join(", ")}` : "No instrument name found"}
                      </span>
                      {seg && (
                        <span>
                          Part: <b>{seg.name.trim() || "New part"}</b>{seg.skip && " (not saved)"}
                        </span>
                      )}
                      {seg && (
                        <button type="button" className="dashed" onClick={() => onStartPart(page)}>
                          Start a new part here
                        </button>
                      )}
                    </>
                  )}
                </MeasuredInfo>
              </div>
            );
          })}
        </div>
      </div>
      {/* in <body>, so it shows above the panel beside it: this panel is sticky, a stacking context of its own */}
      {preview && createPortal(<PagePreview {...preview} />, document.body)}
      {opened && createPortal(<PageViewer {...opened} onClose={closePage} />, document.body)}
    </section>
  );
}

// The text beside a page, holding the part's card on its first page. It tells onHeight(id, px) how tall its
// row must be to fit it, whenever that changes (as the card shows a problem, say; the folder box opens over the rows).
function MeasuredInfo({ id, onHeight, children }) {
  const box = useRef(null);
  useEffect(() => {
    const el = box.current;
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => onHeight(id, Math.ceil(el.offsetHeight) + ROW_PADDING));
    observer.observe(el);
    return () => observer.disconnect();
  }, [id, onHeight]);
  return <div className="page-info" ref={box}>{children}</div>;
}

// A page shown big beside its thumbnail (rect), as tall as the window allows, kept inside the window
function PagePreview({ page, url, rect }) {
  const margin = 16;
  const height = Math.min(window.innerHeight - 2 * margin, 1000);
  const top = Math.min(Math.max(rect.top + rect.height / 2 - height / 2, margin), window.innerHeight - height - margin);
  const left = rect.right + 12;
  return (
    <div className="page-preview" style={{ top, left, height, maxWidth: window.innerWidth - left - margin }}>
      <img src={url} alt={`Page ${page}, enlarged`} draggable={false} />
    </div>
  );
}

// A page filling the screen, for reading it on a phone. Tapping the page zooms in and out; zoomed in, it scrolls.
function PageViewer({ page, url, onClose }) {
  const [zoomed, setZoomed] = useState(false);
  const closeButton = useRef(null);

  // the page behind can't be scrolled or focused meanwhile; the focus goes back to the thumbnail afterwards
  useEffect(() => {
    const opener = document.activeElement;
    const app = document.getElementById("root");
    const { overflow } = document.body.style;
    closeButton.current.focus();
    document.body.style.overflow = "hidden";
    if (app) app.inert = true;
    return () => {
      document.body.style.overflow = overflow;
      if (app) app.inert = false;
      opener?.focus?.({ preventScroll: true });
    };
  }, []);
  useEffect(() => {
    const onKeyDown = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return (
    <div className="page-viewer" role="dialog" aria-modal="true" aria-label={`Page ${page}`}>
      <div className="page-viewer-bar">
        <strong>Page {page}</strong>
        <button type="button" onClick={() => setZoomed((z) => !z)}>{zoomed ? "Zoom out" : "Zoom in"}</button>
        <button type="button" ref={closeButton} onClick={onClose}>Close</button>
      </div>
      <div className="page-viewer-scroll">
        <img
          className={zoomed ? "zoomed" : ""}
          src={url}
          alt={`Page ${page}, full screen`}
          draggable={false}
          onClick={() => setZoomed((z) => !z)}
        />
      </div>
    </div>
  );
}

// One page's image, fetched only when it scrolls near the view: root's (a ref), or the window's if root is null
function PageImage({ page, loadImage, root, onHover, onLeave, onOpen }) {
  const box = useRef(null);
  const [url, setUrl] = useState(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0); // bumped by "Try again"

  useEffect(() => {
    let stopped = false;
    const load = () =>
      loadImage(page).then(
        (u) => !stopped && setUrl(u),
        () => !stopped && setFailed(true),
      );
    if (typeof IntersectionObserver === "undefined") {
      load();
      return () => {
        stopped = true;
      };
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          observer.disconnect();
          load();
        }
      },
      { root: root?.current ?? null, rootMargin: `${ROW_HEIGHT * 3}px 0px` },
    );
    observer.observe(box.current);
    return () => {
      stopped = true;
      observer.disconnect();
    };
  }, [page, loadImage, root, attempt]);

  const retry = () => {
    setFailed(false);
    setAttempt((n) => n + 1);
  };

  return (
    <div
      className="page-image"
      ref={box}
      // a mouse only: a tap opens the page instead
      onPointerEnter={(e) => e.pointerType === "mouse" && url && onHover?.(page, url, box.current)}
      onPointerLeave={() => onLeave?.(page)}
    >
      {url ? (
        <button type="button" className="page-open" onClick={() => onOpen(page, url)}>
          <img src={url} alt={`Page ${page}`} draggable={false} />
        </button>
      ) : (
        <span className="hint">
          {failed ? (
            <>
              Could not load this page.{" "}
              <button type="button" className="link-button" onClick={retry}>Try again</button>
            </>
          ) : `Page ${page}`}
        </span>
      )}
    </div>
  );
}

function PartCard({ scanned, seg, thumbnail, index, count, colour, ocrLines, selected, problems, copy, canCopy, onCopy, onSelect, onRename, onSkip,
  onSplit, onJoinAbove, onJoinBelow, flat, folders, onFolder }) {
  const pages = formatPages(Array.from({ length: seg.last - seg.first + 1 }, (_, i) => seg.first + i));
  const read = !scanned ? "from the bookmarks" : ocrLines.length ? `scan read ${ocrLines.map((l) => `“${l}”`).join(", ")}` : "no instrument name found";
  return (
    <div
      className={`part${selected ? " selected" : ""}${seg.skip ? " skipped" : ""}`}
      style={{ borderTopColor: colour ?? undefined }}
      onClick={onSelect}
    >
      <div className="part-top">
        {thumbnail}
        <div className="part-about">
          <div className="part-name">
            <input
              value={seg.name}
              placeholder="Name this part, eg. Trumpet 2"
              aria-label={`Name of part ${index + 1}`}
              aria-invalid={problems.length > 0}
              maxLength={120}
              onFocus={onSelect}
              onChange={(e) => onRename(e.target.value)}
            />
          </div>
          <p className="hint">
            {pages[0].toUpperCase() + pages.slice(1)} · {read}
            {seg.skip && " · not saved"}
            {copy && ` · copy ${copy} of this part, not saved again`}
          </p>
        </div>
      </div>
      {seg.folder && !seg.skip && !copy && !flat && (
        <p className="hint part-folder">
          In the folder <b>{seg.folder}</b>{" "}
          <button type="button" className="link-button" onClick={(e) => { e.stopPropagation(); onFolder(null); }}>
            Use the usual folder
          </button>
        </p>
      )}
      {problems.map((p) => <p key={p.message} role="alert" className="problem">{p.message}</p>)}
      {/* the buttons choose what is selected themselves; a click must not reach the card's onSelect */}
      <div className="part-actions" onClick={(e) => e.stopPropagation()}>
        <button type="button" onClick={() => { onSelect(); onSkip(!seg.skip); }}>
          {seg.skip ? "Save these pages" : "Don't save these pages"}
        </button>
        {copy ? <button type="button" onClick={() => onCopy(false)}>Not a copy</button>
          : canCopy && <button type="button" onClick={() => onCopy(true)}>This is another copy</button>}
        {seg.last > seg.first && <button type="button" onClick={onSplit}>Split this part in two</button>}
        {index > 0 && <button type="button" onClick={onJoinAbove}>Join with part above</button>}
        {index === 0 && count > 1 && <button type="button" onClick={onJoinBelow}>Join with part below</button>}
        {!seg.skip && !copy && !flat && (
          <FolderPicker
            index={index}
            current={seg.folder}
            folders={folders}
            onOpen={onSelect}
            onChoose={onFolder}
          />
        )}
      </div>
    </div>
  );
}

// "Add to a folder": a box to type a folder name in. A name the score already has a folder for puts the part
// in that folder; any other makes a new one. A name only a little different from one of the score's folders
// or from a common instrument name asks "Did you mean …?" first, with a button for each name: the suggestion
// and the name as typed. Cancel goes back to the box.
function FolderPicker({ index, current, folders, onOpen, onChoose }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [question, setQuestion] = useState(null); // checkFolderName's "suggest" answer, while asking
  const [error, setError] = useState(null);
  const id = `folder-${index}`;

  const start = () => {
    onOpen();
    setText(current ?? "");
    setError(null);
    setQuestion(null);
    setOpen(true);
  };
  const close = () => {
    setOpen(false);
    setQuestion(null);
  };
  const choose = (name) => {
    onChoose(name);
    close();
  };
  const submit = (e) => {
    e.preventDefault();
    const check = checkFolderName(text, folders);
    if (check.kind === "empty") setError("Type a name for the folder.");
    else if (check.kind === "suggest") setQuestion(check);
    else choose(check.name);
  };

  const button = (
    <button type="button" aria-expanded={open} onClick={open ? close : start}>
      {current ? "Change folder" : "Add to a folder"}
    </button>
  );
  if (!open) return button;
  if (question) {
    return (<>
      {button}
      <div
        className="folder-pop folder-question"
        role="alertdialog"
        aria-labelledby={`${id}-ask`}
        aria-describedby={`${id}-why`}
      >
        <p id={`${id}-ask`}><b>Did you mean “{question.suggestion}”?</b></p>
        <p id={`${id}-why`} className="hint">
          {question.existing
            ? `This score already has a folder called “${question.suggestion}”.`
            : `“${question.suggestion}” is a common name for a band folder.`}{" "}
          Choose the name to use.
        </p>
        <div className="folder-buttons">
          <button type="button" className="primary-small" autoFocus onClick={() => choose(question.suggestion)}>
            {question.suggestion}
          </button>
          <button type="button" onClick={() => choose(question.name)}>{question.name}</button>
          <button type="button" onClick={() => setQuestion(null)}>Cancel</button>
        </div>
      </div>
    </>);
  }
  return (<>
    {button}
    <form className="folder-pop folder-form" onSubmit={submit} onKeyDown={(e) => e.key === "Escape" && close()}>
      <label htmlFor={id}>Folder name</label>
      <input
        id={id}
        value={text}
        list="folder-names"
        placeholder="eg. Trumpet or Woodwinds"
        maxLength={120}
        autoFocus
        aria-invalid={!!error}
        aria-describedby={error ? `${id}-error` : undefined}
        onChange={(e) => {
          setText(e.target.value);
          setError(null);
        }}
      />
      {error && <p id={`${id}-error`} role="alert" className="problem">{error}</p>}
      <div className="folder-buttons">
        <button type="submit">Add</button>
        <button type="button" onClick={close}>Cancel</button>
      </div>
    </form>
  </>);
}

export default ReviewSplit;
