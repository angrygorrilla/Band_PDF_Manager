// The buttons and links pressed lately, kept in memory only, to go with a bug report. Only what a control is
// called is kept, never what was typed. Anything inside [data-report-ui] (the report box itself) is left out.
const KEEP = 50;
const MAX_LABEL = 200;
const CONTROLS = "button, a[href], summary, select, [role=button], input[type=checkbox], input[type=radio], input[type=file]";

let actions = [];

function labelOf(control) {
  const text = control.getAttribute("aria-label")
    || (control.tagName === "SELECT" ? "Drop-down list" : control.textContent)
    || control.querySelector("img[alt]")?.alt
    || control.title;
  return (text ?? "").replace(/\s+/g, " ").trim().slice(0, MAX_LABEL) || `(${control.tagName.toLowerCase()} without a name)`;
}

function onClick(event) {
  const control = event.target.closest?.(CONTROLS);
  if (!control || control.closest("[data-report-ui]")) return;
  actions = [...actions, { at: new Date().toISOString(), label: labelOf(control) }].slice(-KEEP);
}

// Start keeping them; returns a function that stops, and forgets them
export function recordActions() {
  // capture: a handler that stops the click, or removes the button, must not hide it from the log
  document.addEventListener("click", onClick, true);
  return () => {
    document.removeEventListener("click", onClick, true);
    actions = [];
  };
}

// oldest first
export const recentActions = () => actions;
