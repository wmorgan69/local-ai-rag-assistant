// Run on Windows: node tests\deployment\avalonia-novnc-e2e.cjs
// Requires Podman, the cached desktop and Python images, and the presentation's Playwright.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { randomBytes, randomUUID } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");
const { createDesktopDriver, eventually } = require("./avalonia-novnc-driver.cjs");

const root = path.resolve(__dirname, "../..");
const requirePresentation = createRequire(path.join(root, "apps/presentation/package.json"));
const { chromium } = requirePresentation("playwright");
const desktopImage = process.env.RAG_E2E_IMAGE || "repo-rag-avalonia:local";
const retryOnly = process.env.RAG_E2E_MERMAID_RETRY_ONLY === "1";
const fixtureImage = "docker.io/library/python:3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5";
const owner = randomUUID().replaceAll("-", "");
const prefix = `rag-e2e-${owner.slice(0, 12)}`;
const containers = [];
const networks = [];
let browser;
let driver;
let stopping = false;
let cleanupPromise;

console.log(`Isolated desktop test owner: ${owner}`);

function podmanRaw(...args) {
  return execFileSync("podman", args, { encoding: "utf8", timeout: 60000 }).trim();
}

function podman(...args) {
  if (stopping) throw new Error("Desktop test is stopping");
  return podmanRaw(...args);
}

function createContainer(name, ...args) {
  const id = podman("create", "--pull=never", "--name", `${prefix}-${name}`,
    "--label", `rag-e2e-owner=${owner}`, "--cpus", "1", "--memory", "768m",
    "--pids-limit", "128", "--security-opt", "no-new-privileges",
    "--cap-drop", "ALL", ...args);
  assert.match(id, /^[a-f0-9]{12,64}$/);
  containers.push(id);
  podman("start", id);
  return id;
}

function publishedPort(id, port) {
  const result = podman("port", id, `${port}/tcp`);
  const match = /^127\.0\.0\.1:(\d+)$/.exec(result);
  assert.ok(match, `expected loopback-only published port, got ${result}`);
  return Number(match[1]);
}

async function main() {
  for (const image of [desktopImage, fixtureImage])
    podman("image", "exists", image);
  for (const [name, internal] of [[prefix, true], [`${prefix}-ingress`, false]]) {
    podman("network", "create", ...(internal ? ["--internal"] : []),
      "--label", `rag-e2e-owner=${owner}`, name);
    networks.push(name);
    assert.match(podman("network", "inspect", "--format", "{{.ID}}", name), /^[a-f0-9]{12,64}$/);
  }
  const source = fs.readFileSync(path.join(__dirname, "avalonia-e2e-fixture.py")).toString("base64");
  const api = createContainer("api", "--network", `${prefix}:alias=synthetic-api`,
    "--read-only", "-e", `FIXTURE=${source}`,
    fixtureImage,
    "python", "-c", "import base64,os;exec(base64.b64decode(os.environ['FIXTURE']))");
  const state = async () => JSON.parse(podman("exec", api, "python", "-c",
    "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/_test/state',timeout=2).read().decode())"));
  const setOffline = offline => podman("exec", api, "python", "-c",
    `import urllib.request;urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/_test/offline',data=b'{"offline":${offline}}',headers={'Content-Type':'application/json'}),timeout=2).read()`);
  await eventually(async () => (await state()).events, "Synthetic API not ready");
  createContainer("desktop", "--network", `${prefix}:alias=desktop-display`,
    "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
    "--tmpfs", "/run/secrets:rw,nosuid,size=1m,mode=1777",
    "-e", "XDG_RUNTIME_DIR=/tmp/runtime",
    "-e", "RAG_API_URL=http://synthetic-api:8000",
    "-e", "RAG_API_TOKEN_FILE=/run/secrets/token",
    "--entrypoint", "/bin/sh", desktopImage, "-c",
    "umask 077; printf %s synthetic-desktop-token-0123456789 > /run/secrets/token; exec /usr/local/bin/avalonia-start.sh");
  // Only this fixed-destination TCP relay joins the ingress network. The desktop and API
  // remain on the internal network; nothing mounts the host or reads real credentials.
  const relayToken = randomBytes(32).toString("hex");
  const relayCode = `
import hmac,os,select,socket,socketserver
class Relay(socketserver.BaseRequestHandler):
 def handle(self):
  self.request.settimeout(10)
  data=b''
  while b'\\r\\n\\r\\n' not in data and len(data)<16384:
   chunk=self.request.recv(4096)
   if not chunk: return
   data+=chunk
  headers=data.split(b'\\r\\n\\r\\n',1)[0].split(b'\\r\\n')[1:]
  cookies=[]
  for header in headers:
   name,sep,value=header.partition(b':')
   if sep and name.lower()==b'cookie': cookies.extend(value.strip().split(b';'))
  expected=b'rag_e2e='+os.environ['RAG_E2E_RELAY_TOKEN'].encode()
  if b'\\r\\n\\r\\n' not in data or not any(hmac.compare_digest(cookie.strip(),expected) for cookie in cookies):
   self.request.sendall(b'HTTP/1.1 403 Forbidden\\r\\nContent-Length: 0\\r\\nConnection: close\\r\\n\\r\\n')
   return
  self.request.settimeout(None)
  with socket.create_connection(('desktop-display',6080),timeout=10) as upstream:
   upstream.settimeout(None)
   upstream.sendall(data)
   while True:
    readable,_,_=select.select([self.request,upstream],[],[])
    for source in readable:
     data=source.recv(65536)
     if not data: return
     (upstream if source is self.request else self.request).sendall(data)
class Server(socketserver.ThreadingTCPServer):
 allow_reuse_address=True
 daemon_threads=True
Server(('0.0.0.0',6080),Relay).serve_forever()
`;
  let relay;
  process.env.RAG_E2E_RELAY_TOKEN = relayToken;
  try {
    relay = createContainer("relay", "--network", `${prefix}-ingress`,
      "--network", prefix, "--read-only", "-p", "127.0.0.1::6080",
      "-e", "RAG_E2E_RELAY_TOKEN",
      fixtureImage, "python", "-c", relayCode);
  } finally {
    delete process.env.RAG_E2E_RELAY_TOKEN;
  }
  const port = publishedPort(relay, 6080);
  browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  await eventually(async () => {
    const response = await page.request.get(`http://127.0.0.1:${port}/vnc.html`, { timeout: 2000 });
    assert.equal(response.status(), 403, "Relay must reject unauthenticated requests");
    return true;
  }, "Unauthenticated relay rejection failed");
  await page.context().addCookies([{
    name: "rag_e2e", value: relayToken, url: `http://127.0.0.1:${port}/`,
    httpOnly: true, sameSite: "Strict",
  }]);
  driver = createDesktopDriver(page, owner);
  const { findText, clickText } = driver;
  await eventually(async () => {
    await page.goto(`http://127.0.0.1:${port}/vnc.html?autoconnect=true&resize=scale`, { timeout: 3000 });
    return true;
  }, "Desktop relay did not become ready", 60000);
  await findText("Local / connected", 60000);
  await findText("Synthetic repository");
  if (retryOnly) {
    const evidence = process.env.RAG_E2E_EVIDENCE_DIR;
    async function capture(label) {
      const buffer = await page.screenshot();
      if (evidence) {
        const file = path.join(evidence, `mermaid-retry-${label}-${owner}.png`);
        fs.writeFileSync(file, buffer, { flag: "wx" });
        console.log(`Synthetic ${label} evidence: ${file}`);
      }
      return buffer;
    }
    await clickText("Ask a repository question");
    await page.keyboard.type("Show the synthetic diagram");
    const ask = await findText("Ask", 30000, true);
    await page.mouse.click(ask.x, ask.y);
    await findText("Synthetic answer proves citation", 30000);
    await page.mouse.move(900, 700);
    await page.mouse.wheel(0, 750);
    await clickText("fixture.py");
    await page.waitForTimeout(1000);
    await page.mouse.move(900, 700);
    for (let i = 0; i < 12; i++) {
      await page.mouse.wheel(0, 500);
      await page.waitForTimeout(100);
    }
    await findText("Retry preview");
    await findText("isolated Mermaid preview is unavailable");
    await findText("graph LR");
    await findText("A[Start]");
    const first = (await state()).events.filter(e => e.path === "/v1/mermaid-renders");
    assert.equal(first.length, 1, "Exactly one automatic preview request must fail");
    assert.equal(first[0].body.source, "graph LR\n  A[Start] --> B[Finish]");
    await capture("failed");
    await clickText("Retry preview");
    await findText("Static preview ready", 30000);
    for (let i = 0; i < 4; i++) {
      await page.mouse.wheel(0, 500);
      await page.waitForTimeout(100);
    }
    await findText("Mermaid source");
    await findText("graph LR");
    await findText("A[Start]");
    const requests = (await state()).events.filter(e => e.path === "/v1/mermaid-renders");
    assert.equal(requests.length, 2, "Retry must cause exactly one additional request");
    assert.deepEqual(requests[1].body, requests[0].body);
    const image = await capture("success");
    const magentaPixels = await page.evaluate(async encoded => {
      const img = new Image();
      img.src = `data:image/png;base64,${encoded}`;
      await img.decode();
      const canvas = document.createElement("canvas");
      canvas.width = img.width;
      canvas.height = img.height;
      const context = canvas.getContext("2d");
      context.drawImage(img, 0, 0);
      const pixels = context.getImageData(0, 0, img.width, img.height).data;
      let count = 0;
      for (let i = 0; i < pixels.length; i += 4)
        if (pixels[i] > 220 && pixels[i + 1] < 50 && pixels[i + 2] > 180) count++;
      return count;
    }, image.toString("base64"));
    assert.ok(magentaPixels > 1000, `Synthetic preview should be clearly visible: ${magentaPixels} pixels`);
    console.log("PASS: synthetic Mermaid failure, retry, visible PNG and retained source");
    return;
  }
  await clickText("Ask a repository question");
  await page.keyboard.type("What is in the fixture?");
  const askButton = await findText("Ask", 30000, true);
  await page.mouse.click(askButton.x, askButton.y);
  await findText("Synthetic answer proves citation", 30000);
  await page.mouse.move(900, 700);
  await page.mouse.wheel(0, 600);
  await findText("fixture.py");
  await clickText("fixture.py");
  await page.mouse.wheel(0, 500);
  await findText("Synthetic excerpt for citation verification");
  const eventsAfterAnswer = (await state()).events;
  assert.ok(eventsAfterAnswer.some(e => e.path === "/v1/answer-jobs" &&
    e.body.question === "What is in the fixture?"));

  await page.mouse.wheel(0, -3000);
  await page.waitForTimeout(1200);
  const desktopSession = eventsAfterAnswer.find(e => e.path === "/v1/repositories")?.session;
  assert.match(desktopSession, /^synthetic-session-\d+$/);
  const otherSession = podman("exec", api, "python", "-c", `
import json,urllib.request
base='http://127.0.0.1:8000'
headers={'Authorization':'Bearer synthetic-desktop-token-0123456789','Content-Type':'application/json'}
session=json.load(urllib.request.urlopen(urllib.request.Request(base+'/v1/sessions',data=b'{}',headers=headers),timeout=5))
headers.update({'X-Session-ID':session['session_id'],'X-Session-Credential':session['session_credential']})
urllib.request.urlopen(urllib.request.Request(base+'/v1/repositories/fixture/index-jobs',data=b'{}',headers=headers),timeout=5).read()
print(session['session_id'])
`);
  assert.match(otherSession, /^synthetic-session-\d+$/);
  assert.notEqual(otherSession, desktopSession);
  await eventually(async () => (await state()).generation === 2, "Other client did not refresh the index");
  await findText("earlier scope or index", 30000);

  await clickText("What is in the fixture?", 30000, true);
  await page.keyboard.press("Home");
  await page.keyboard.press("Shift+End");
  await page.keyboard.type("cancel this answer");
  await findText("cancel this answer", 30000, true);
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await eventually(async () => (await state()).events.some(e =>
    e.path === "/v1/answer-jobs" && e.body.question === "cancel this answer"),
  "Cancellation test answer was not submitted");
  await findText("Answer in progress.");
  await findText("Answering question");
  await findText("Retrieval");
  await page.keyboard.press("Enter");
  await findText("New answer cancelled");
  assert.ok((await state()).events.some(e => /\/v1\/jobs\/answer-\d+\/cancel/.test(e.path)));

  await page.reload();
  await findText("Synthetic answer proves citation", 30000);
  await page.setViewportSize({ width: 800, height: 600 });
  await findText("Repository Assistant");
  await page.setViewportSize({ width: 1280, height: 900 });
  await findText("Local / connected");

  // The index button is below the fold on the desktop, not in browser DOM.
  await page.mouse.move(200, 700);
  await page.mouse.wheel(0, 900);
  await page.waitForTimeout(1200);
  await clickText("refresh index");
  await eventually(async () => (await state()).generation === 3, "Index refresh not submitted");
  await eventually(async () => {
    const events = (await state()).events;
    const index = events.findIndex(e => e.path === "/v1/repositories/fixture/index-jobs" &&
      e.session === desktopSession);
    return index >= 0 && events.slice(index + 1).some(e => e.path === "/v1/repositories");
  }, "Index state not refreshed after the job");
  await findText("Index: success");

  setOffline("true");
  await findText("Synthetic API offline", 30000);
  setOffline("false");
  await findText("Local / connected", 30000);
  const beforeExpiry = await state();
  const oldSession = beforeExpiry.events.filter(e => e.path === "/v1/repositories").at(-1)?.session;
  assert.match(oldSession, /^synthetic-session-\d+$/);
  const priorSessions = new Set(Object.keys(beforeExpiry.sessions));
  podman("exec", api, "python", "-c",
    `import urllib.request;urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/_test/expire',data=b'{"session_id":"${oldSession}"}',headers={'Content-Type':'application/json'}),timeout=2).read()`);
  await eventually(async () => (await state()).events.some(e =>
    e.path === "/v1/repositories" && e.session && !priorSessions.has(e.session)),
  "Desktop did not recover an expired API session", 30000);
  await findText("Local / connected", 30000);
  console.log("PASS: synthetic answer/citation, cancellation, cross-client index refresh, session expiry, noVNC reload, viewport scaling and API reconnect");
}

async function cleanup() {
  const errors = [];
  if (driver) {
    try { driver.dispose(); } catch (e) { errors.push(e.message); }
  }
  if (browser) await browser.close().catch(e => errors.push(e.message));
  for (const id of containers.reverse()) {
    try {
      const label = podmanRaw("inspect", "--format", '{{index .Config.Labels "rag-e2e-owner"}}', id);
      if (label !== owner) throw new Error(`Container ownership mismatch: ${id}`);
      podmanRaw("rm", "-f", id);
    } catch (e) { errors.push(e.message); }
  }
  for (const network of networks.reverse()) {
    try {
      const label = podmanRaw("network", "inspect", "--format", '{{index .Labels "rag-e2e-owner"}}', network);
      if (label !== owner) throw new Error(`Network ownership mismatch: ${network}`);
      podmanRaw("network", "rm", network);
    } catch (e) { errors.push(e.message); }
  }
  if (errors.length) throw new Error(`Cleanup failed: ${errors.join("; ")}`);
}

function cleanupOnce() {
  if (!cleanupPromise) cleanupPromise = cleanup();
  return cleanupPromise;
}

function stop(code) {
  if (stopping) return;
  stopping = true;
  process.exitCode = code;
  cleanupOnce().catch(error => console.error(error.stack))
    .finally(() => process.exit(process.exitCode));
}

process.once("SIGINT", () => stop(130));
process.once("SIGTERM", () => stop(143));
process.on("message", message => {
  if (message === "stop") stop(143);
});

main().catch(error => {
  console.error(error.stack);
  if (!stopping) process.exitCode = 1;
}).finally(async () => {
  try { await cleanupOnce(); }
  catch (error) { console.error(error.stack); process.exitCode = 1; }
  if (process.connected) process.disconnect();
});
