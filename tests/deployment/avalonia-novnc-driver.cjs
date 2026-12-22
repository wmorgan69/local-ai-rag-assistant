// Browser helpers intentionally use OCR of desktop pixels, not noVNC DOM semantics.
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

async function eventually(fn, message, timeout = 30000) {
  const end = Date.now() + timeout;
  let error;
  while (Date.now() < end) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (e) { error = e; }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error(`${message}${error ? `: ${error.message}` : ""}`);
}

function createDesktopDriver(page, owner) {
  if (!/^[a-f0-9]{32}$/.test(owner)) throw new Error("Invalid desktop test owner");
  const screenshot = path.join(process.cwd(), `.rag-e2e-ocr-${owner}.png`);
  fs.closeSync(fs.openSync(screenshot, "wx"));
  async function ocr() {
    await page.screenshot({ path: screenshot });
    const output = execFileSync("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
      path.join(__dirname, "avalonia-e2e-ocr.ps1"), "-Image", screenshot],
    { encoding: "utf8", timeout: 20000 });
    return JSON.parse(output);
  }
  async function findText(text, timeout = 30000, exact = false) {
    let last = [];
    const end = Date.now() + timeout;
    const normalize = value => value.trim().toLowerCase()
      .replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "");
    while (Date.now() < end) {
      last = await ocr();
      const line = last.find(item => exact
        ? normalize(item.text) === normalize(text)
        : item.text.toLowerCase().includes(text.toLowerCase()));
      if (line) return line;
      await new Promise(resolve => setTimeout(resolve, 500));
    }
    throw new Error(`Desktop did not show "${text}"; visible OCR: ${last.map(x => x.text).join(" | ")}`);
  }
  async function clickText(text, timeout, exact = false) {
    const line = await findText(text, timeout, exact);
    if (process.env.RAG_E2E_DEBUG) console.log("click", text, line);
    await page.mouse.click(line.x, line.y);
  }
  return {
    findText, clickText,
    dispose() {
      if (fs.existsSync(screenshot)) fs.unlinkSync(screenshot);
    },
  };
}

module.exports = { createDesktopDriver, eventually };
