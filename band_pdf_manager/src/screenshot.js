const TIMEOUT_MS = 15000;

// A JPEG of what the window shows now, without anything marked data-report-ui. It is drawn from the page itself, so it
// needs no permission and works on phones. The library is loaded only when it is first needed.
export async function takeScreenshot() {
  // measured first: a phone's keyboard may open, and the page may scroll, while the library loads
  const view = { x: window.scrollX, y: window.scrollY, width: window.innerWidth, height: window.innerHeight };
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error("the screenshot took too long")), TIMEOUT_MS);
  });
  try {
    return await Promise.race([draw(view), timeout]);
  } finally {
    clearTimeout(timer);
  }
}

async function draw(view) {
  const { default: html2canvas } = await import("html2canvas-pro");
  const canvas = await html2canvas(document.documentElement, {
    ...view,
    scale: Math.min(window.devicePixelRatio || 1, 2),
    backgroundColor: getComputedStyle(document.documentElement).backgroundColor,
    ignoreElements: (el) => el.hasAttribute("data-report-ui"),
    imageTimeout: 5000,
    logging: false,
  });
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("the screenshot is empty"))), "image/jpeg", 0.85);
  });
}
