const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const puppeteer = require("puppeteer-core");

async function main() {
  const [composition, browserPath, destination] = process.argv.slice(2);
  const browser = await puppeteer.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage();
    const html = fs.readFileSync(path.join(composition, "index.html"), "utf8");
    const width = Number(html.match(/data-width="(\d+)"/)[1]);
    const height = Number(html.match(/data-height="(\d+)"/)[1]);
    await page.setViewport({ width, height, deviceScaleFactor: 1 });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(pathToFileURL(path.join(composition, "index.html")).href, { waitUntil: "load", timeout: 60000 });
    await page.evaluate(() => document.fonts.ready);
    const result = await page.evaluate(() => {
      const clips = Array.from(document.querySelectorAll(".clip"));
      const graphics = clips.filter(clip => clip.classList.contains("scene"));
      const captions = clips.filter(clip => clip.classList.contains("caption"));
      const overlays = clips.filter(clip => clip.classList.contains("custom-overlay"));
      const samples = [];
      for (const clip of [...graphics, ...captions, ...overlays]) {
        const start = Number(clip.dataset.start);
        const duration = Number(clip.dataset.nominalDuration || clip.dataset.duration);
        samples.push({ id: clip.id, time: start + duration * 0.65 });
        if (clip.classList.contains("scene") && duration > 2) {
          samples.push({ id: clip.id, time: start + duration * 0.35 });
        }
      }
      const issues = new Map();
      const timeline = window.__timelines.main;
      const innerTextSelector = "h1, .detail, .step b, .event p, .compare-card p, .compare-card h2, .feature, blockquote, figcaption, .metric-value, .chart-label, .line-value, .line-label";
      function report(code, target, time, message) {
        const key = code + ":" + target.id;
        if (!issues.has(key)) issues.set(key, { code, target: target.id, time, message });
      }
      function rectangles(element) {
        const range = document.createRange();
        range.selectNodeContents(element);
        return Array.from(range.getClientRects()).filter(rect => rect.width > 1 && rect.height > 1);
      }
      function overlap(a, b) {
        return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 5 &&
          Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 5;
      }
      for (const sample of samples) {
        timeline.seek(sample.time, false);
        const active = clips.filter(clip => sample.time >= Number(clip.dataset.start) &&
          sample.time < Number(clip.dataset.start) + Number(clip.dataset.duration));
        for (const clip of clips) clip.style.visibility = active.includes(clip) ? "visible" : "hidden";
        const activeCaptions = active.filter(clip => clip.classList.contains("caption"));
        const captionRects = activeCaptions.flatMap(clip => rectangles(clip));
        for (const clip of active) {
          const kind = clip.classList.contains("scene") ? "scene" :
            clip.classList.contains("caption") ? "caption" :
            clip.classList.contains("custom-overlay") ? "overlay" : null;
          if (!kind) continue;
          // Boundary transitions deliberately move clips out of frame; review their settled state.
          const start = Number(clip.dataset.start);
          const end = start + Number(clip.dataset.duration);
          const incoming = JSON.parse(clip.dataset.transitionIn || "null");
          const outgoing = JSON.parse(clip.dataset.transitionOut || "null");
          if (kind === "scene" && (sample.time < start + (incoming?.duration || 0) ||
              sample.time > end - (outgoing?.duration || 0))) continue;
          const bounds = kind === "scene" ? clip.getBoundingClientRect() :
            { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
          const elements = kind === "scene" ? Array.from(clip.querySelectorAll(innerTextSelector)) : [clip];
          for (const element of elements) {
            if (!element.textContent.trim() || getComputedStyle(element).display === "none" ||
                Number(getComputedStyle(element).opacity) < .8) continue;
            const rects = rectangles(element);
            const transformElement = kind === "scene" ? clip.querySelector(".scene-inner") : clip;
            const matrix = new DOMMatrixReadOnly(getComputedStyle(transformElement).transform);
            const scale = Math.hypot(matrix.a, matrix.b);
            const effectiveFont = parseFloat(getComputedStyle(element).fontSize) * scale;
            const minimum = window.innerHeight * (kind === "caption" ? .026 : element.tagName === "H1" ? .035 : .018);
            if (effectiveFont + 1 < minimum) {
              report("small_text", clip, sample.time, "Text appears smaller than the recommended minimum.");
            }
            if (rects.some(rect => rect.left < Math.max(0, bounds.left) - 3 ||
                rect.top < Math.max(0, bounds.top) - 3 ||
                rect.right > Math.min(window.innerWidth, bounds.right) + 3 ||
                rect.bottom > Math.min(window.innerHeight, bounds.bottom) + 3)) {
              report("text_overflow", clip, sample.time, "Visible text extends outside the video or its containing scene.");
            }
            if (kind === "scene" && rects.some(rect => captionRects.some(caption => overlap(rect, caption)))) {
              report("caption_collision", clip, sample.time, "On-screen scene text overlaps subtitle text.");
            }
          }
          if (kind === "caption" && activeCaptions.some(other => other !== clip &&
              rectangles(clip).some(rect => rectangles(other).some(candidate => overlap(rect, candidate))))) {
            report("caption_overlap", clip, sample.time, "Two visible subtitle clips overlap.");
          }
        }
      }
      return { samples: samples.length, issues: Array.from(issues.values()) };
    });
    result.page_errors = pageErrors;
    fs.writeFileSync(destination, JSON.stringify(result, null, 2), "utf8");
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
