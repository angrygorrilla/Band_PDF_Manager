// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { recentActions, recordActions } from "./actionLog";

const labels = () => recentActions().map((a) => a.label);

describe("actionLog", () => {
  let stop;
  beforeEach(() => {
    stop = recordActions();
  });
  afterEach(() => {
    stop();
    document.body.innerHTML = "";
  });

  it("keeps what was pressed, and when", () => {
    document.body.innerHTML = `
      <button id="a"> Check   <b id="inner">parts</b></button><button id="b" aria-label="Start of Flute">x</button>
      <a id="c" href="#x">Full score</a><button id="d"><img alt="Page 3"></button><button id="e"></button>`;
    for (const id of ["inner", "b", "c", "d", "e"]) document.getElementById(id).click();
    expect(labels()).toEqual(["Check parts", "Start of Flute", "Full score", "Page 3", "(button without a name)"]);
    expect(new Date(recentActions()[0].at).getTime()).toBeGreaterThan(Date.now() - 60000);
  });

  it("leaves out text, typing and the report box", () => {
    document.body.innerHTML = `<p id="a">Words</p><input id="b" value="secret">
      <div data-report-ui><button id="c">Send report</button></div>`;
    for (const id of ["a", "b", "c"]) document.getElementById(id).click();
    expect(labels()).toEqual([]);
  });

  it("sees a press whose handler stops it, and keeps only the last 50", () => {
    document.body.innerHTML = `<button id="a">Save</button>`;
    const button = document.getElementById("a");
    button.addEventListener("click", (e) => e.stopPropagation());
    for (let i = 0; i < 55; i++) {
      button.textContent = `Press ${i}`;
      button.click();
    }
    expect(labels()).toHaveLength(50);
    expect(labels().at(-1)).toBe("Press 54");
  });

  it("forgets them once stopped", () => {
    document.body.innerHTML = `<button id="a">Save</button>`;
    document.getElementById("a").click();
    stop();
    document.getElementById("a").click();
    expect(labels()).toEqual([]);
  });
});
