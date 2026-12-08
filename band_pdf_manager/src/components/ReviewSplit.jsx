import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useApi } from "../useApi";
import {
  driveFileName,
  formatPages,
  fromProposal,
  guessPartName,
  instrumentOf,
  isChanged,
  joinWithNext,
  moveBoundary,
  nameKey,
  previewFiles,
  rename,
  segmentColours,
  setSkip,
  skippedPages,
  splitAt,
  toRequest,
  validate,
} from "../splitModel";
import "./ReviewSplit.css";

// Every page row has the same height, so page positions (for drawing the part line and for dragging
// a dot) are simple arithmetic and don't need measuring.
export const ROW_HEIGHT = 168;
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

  const edit = useCallback((change) => {
    setSegments((prev) => change(prev));
    setServerProblems([]);
    setActionError(null);
  }, []);

  const changed = isChanged(segments, original);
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
  const pageCount = data?.page_count ?? 0;
  const colours = useMemo(() => segmentColours(segments), [segments]);
  const files = useMemo(() => previewFiles(segments), [segments]);
  const notSaved = useMemo(() => skippedPages(segments), [segments]);
  const problems = useMemo(() => [...validate(segments), ...serverProblems], [segments, serverProblems]);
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

  const title = data.job.title;
  // Trumpet 1 and Trumpet 2 are one instrument
  const instruments = new Set(original.filter((s) => !s.skip).map((s) => baseName(s.name).toLowerCase())).size;

  // split part `index` so a new part starts at `page`. The new part is named from what OCR read on
  // that page if it gives a part number ("Trumpet in Bb 2" -> "Trumpet 2"); if so, and the old part is
  // still called just "Trumpet", it is numbered from its own first page too ("Trumpet 1").
  const splitPart = (index, page) => {
    const seg = segments[index];
    const base = baseName(seg.name);
    // numbered parts of this instrument in the first `count` parts (a 9 is a part only after 8 of them)
    const numberedParts = (count) => new Set(segments.slice(0, count)
      .filter((s) => !s.skip && baseName(s.name).toLowerCase() === base.toLowerCase() && s.name !== baseName(s.name))
      .map((s) => nameKey(s.name))).size;
    const guess = guessPartName(base, ocr[page - 1], numberedParts(index + 1));
    const newName = guess !== seg.name ? guess : "";
    const oldName = guessPartName(base, ocr[seg.first - 1], numberedParts(index));
    edit((prev) => {
      const next = splitAt(prev, page, newName);
      return newName && seg.name === base && oldName !== base && nameKey(oldName) !== nameKey(newName)
        ? rename(next, index, oldName)
        : next;
    });
    setSelected(index + 1);
  };

  const startPartAt = (page) => splitPart(segments.findIndex((s) => s.first <= page && page <= s.last), page);

  const splitSelected = () => {
    const seg = segments[current];
    splitPart(current, seg.first + Math.ceil((seg.last - seg.first + 1) / 2));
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
      onSaved(await api.json(`/jobs/${jobId}/split`, { method: "PUT", body: toRequest(segments) }));
    } catch (error) {
      if (error.code === "invalid_split") setServerProblems(error.body.problems ?? []);
      setActionError(error.message);
      setBusy(null);
    }
  };

  const cancel = async () => {
    if (!window.confirm("Cancel this upload? Nothing will be saved to Google Drive. "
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
      <h2 id="review-title">{title}</h2>
      <p className="review-intro">
        {plural(pageCount, "page")}. The scan found {plural(instruments, "instrument")}. Check where each part
        starts, give each part a name, then save. Nothing is in Google Drive until you save.
        {expires && (
          <> If nobody saves it by {expires.toLocaleDateString(undefined, { dateStyle: "medium" })}, this
            upload is removed.</>
        )}
      </p>

      <div className="review-body">
        <ScorePages
          segments={segments}
          colours={colours}
          ocr={ocr}
          pageCount={pageCount}
          selected={current}
          onSelect={setSelected}
          onMove={(index, first) => edit((prev) => moveBoundary(prev, index, first))}
          onStartPart={startPartAt}
          loadImage={loadImage}
        />

        <aside className="review-side">
          <section className="panel" aria-labelledby="parts-title">
            <h3 id="parts-title">Parts ({segments.length})</h3>
            <ol className="parts">
              {segments.map((seg, i) => (
                <PartCard
                  key={seg.id}
                  seg={seg}
                  index={i}
                  count={segments.length}
                  colour={colours[i]}
                  ocrLines={unique(ocr.slice(seg.first - 1, seg.last))}
                  selected={i === current}
                  problems={problemsFor(i)}
                  onSelect={() => setSelected(i)}
                  onRename={(name) => edit((prev) => rename(prev, i, name))}
                  onSkip={(skip) => edit((prev) => setSkip(prev, i, skip))}
                  onJoinAbove={() => join(i - 1)}
                  onJoinBelow={() => join(i)}
                />
              ))}
            </ol>
            <button
              className="dashed wide"
              onClick={splitSelected}
              disabled={!segments[current] || segments[current].first === segments[current].last}
            >
              + Split the selected part in two
            </button>
          </section>

          <section className="panel" aria-labelledby="files-title">
            <h3 id="files-title">Files that will be saved</h3>
            <p className="hint">
              In Google Drive › Band PDF Manager › {title}. Parts with the same name are joined into one file.
              An instrument with several parts gets a folder of its own, and every part is numbered.
            </p>
            <ul className="files">
              {files.map((f) => (
                <li key={f.name.toLowerCase()}>
                  <span>{f.folder && <span className="hint">{f.folder} › </span>}{driveFileName(title, f.name)}</span>
                  <span className="hint">{formatPages(f.pages)}</span>
                </li>
              ))}
            </ul>
            <p className="hint">
              {notSaved.length ? `Not saved: ${formatPages(notSaved)}. ` : ""}The full score is always saved too.
            </p>
          </section>

          {generalProblems.map((p) => <p key={p.message} role="alert" className="problem">{p.message}</p>)}
          {actionError && !problems.length && <p role="alert" className="problem">{actionError}</p>}

          <button className="primary wide" onClick={save} disabled={busy !== null || problems.length > 0}>
            {busy === "saving" ? "Saving…" : `Save ${plural(files.length, "part")} to Google Drive`}
          </button>
          <div className="review-actions">
            <button onClick={() => edit(() => original)} disabled={!changed || busy !== null}>Undo my changes</button>
            <button className="danger" onClick={cancel} disabled={busy !== null}>
              {busy === "cancelling" ? "Cancelling…" : "Cancel this upload"}
            </button>
          </div>
        </aside>
      </div>
    </section>
  );
};

// The score's pages, with a coloured line beside them showing which part each page goes to.
// Each part after the first has a dot at its first page: drag it, or focus it and use the arrow keys,
// to move where the part starts.
function ScorePages({ segments, colours, ocr, pageCount, selected, onSelect, onMove, onStartPart, loadImage }) {
  const scroller = useRef(null);
  const content = useRef(null);
  const dragging = useRef(null); // index of the part whose dot is being dragged

  const pageAt = (clientY) => {
    const y = clientY - content.current.getBoundingClientRect().top;
    return Math.min(Math.max(Math.round((y - DOT_Y) / ROW_HEIGHT) + 1, 1), pageCount);
  };

  const onPointerDown = (e, index) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    e.currentTarget.focus();
    dragging.current = index;
    onSelect(index);
  };
  const onPointerMove = (e, index) => {
    if (dragging.current !== index) return;
    // scroll when dragging near the top or bottom edge
    const box = scroller.current.getBoundingClientRect();
    if (e.clientY < box.top + 40) scroller.current.scrollBy(0, -ROW_HEIGHT / 8);
    else if (e.clientY > box.bottom - 40) scroller.current.scrollBy(0, ROW_HEIGHT / 8);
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
      <h3 id="pages-title">Score pages</h3>
      <p className="hint">
        The coloured line shows which part each page goes to. Drag a dot up or down (or focus it and use the
        arrow keys) to move where a part starts.
      </p>
      <div className="pages-scroll" ref={scroller}>
        <div className="pages" ref={content} style={{ height: pageCount * ROW_HEIGHT }}>
          {segments.map((seg, i) => {
            const top = (seg.first - 1) * ROW_HEIGHT;
            const colour = colours[i];
            const name = seg.name.trim() || "New part";
            return (
              <div key={seg.id} className={`part-line${i === selected ? " selected" : ""}`}>
                <span className="part-tag" style={{ top: top + 4, background: colour ?? undefined }}>
                  {seg.skip ? `${name} (not saved)` : name}
                </span>
                <span
                  className={`line${seg.skip ? " skipped" : ""}`}
                  style={{
                    top: top + DOT_Y,
                    height: (seg.last - seg.first + 1) * ROW_HEIGHT - DOT_Y - 6,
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
            return (
              <div key={page} className="page-row" style={{ top: (page - 1) * ROW_HEIGHT, height: ROW_HEIGHT }}>
                <PageImage page={page} loadImage={loadImage} root={scroller} />
                <div className="page-info">
                  <strong>Page {page}</strong>
                  <span className="hint">
                    {lines.length ? `Scan read ${lines.map((l) => `“${l}”`).join(", ")}` : "No instrument name found"}
                  </span>
                  {seg && (
                    <span>
                      Part: <b>{seg.name.trim() || "New part"}</b>{seg.skip && " (not saved)"}
                    </span>
                  )}
                  {seg && seg.first !== page && (
                    <button type="button" className="dashed" onClick={() => onStartPart(page)}>
                      Start a new part here
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}

// One page's image, fetched only when it scrolls near the view
function PageImage({ page, loadImage, root }) {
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
      { root: root.current, rootMargin: `${ROW_HEIGHT * 3}px 0px` },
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
    <div className="page-image" ref={box}>
      {url ? (
        <img src={url} alt={`Page ${page}`} draggable={false} />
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

function PartCard({ seg, index, count, colour, ocrLines, selected, problems, onSelect, onRename, onSkip,
  onJoinAbove, onJoinBelow }) {
  const pages = formatPages(Array.from({ length: seg.last - seg.first + 1 }, (_, i) => seg.first + i));
  const read = ocrLines.length ? `scan read ${ocrLines.map((l) => `“${l}”`).join(", ")}` : "no instrument name found";
  return (
    <li className={`part${selected ? " selected" : ""}${seg.skip ? " skipped" : ""}`} onClick={onSelect}>
      <div className="part-name">
        <span className={`swatch${seg.skip ? " skipped" : ""}`} style={{ background: colour ?? undefined }} />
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
      </p>
      {problems.map((p) => <p key={p.message} role="alert" className="problem">{p.message}</p>)}
      {/* the buttons choose what is selected themselves; a click must not reach the card's onSelect */}
      <div className="part-actions" onClick={(e) => e.stopPropagation()}>
        <button type="button" onClick={() => { onSelect(); onSkip(!seg.skip); }}>
          {seg.skip ? "Save these pages" : "Don't save these pages"}
        </button>
        {index > 0 && <button type="button" onClick={onJoinAbove}>Join with part above</button>}
        {index === 0 && count > 1 && <button type="button" onClick={onJoinBelow}>Join with part below</button>}
      </div>
    </li>
  );
}

export default ReviewSplit;
