// Build a disposable image from a minimal source snapshot, then run the browser test.
const { execFileSync, spawn, spawnSync } = require("node:child_process");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const owner = randomUUID().replaceAll("-", "");
const context = fs.mkdtempSync(path.join(os.tmpdir(), `rag-e2e-context-${owner}-`));
const image = `localhost/rag-e2e-${owner}:local`;
let buildStarted = false;
let stopping = false;
let child;

console.log(`Offline desktop build owner: ${owner}`);
console.log(`Temporary build context: ${context}`);

function stop(code) {
  if (stopping) return;
  stopping = true;
  process.exitCode = code;
  if (child?.connected) {
    child.send("stop", error => {
      if (error) console.error(`Could not request child cleanup: ${error.message}`);
    });
  }
}

process.once("SIGINT", () => stop(130));
process.once("SIGTERM", () => stop(143));

function run(command, args, options) {
  return new Promise((resolve, reject) => {
    if (stopping) return reject(new Error("Desktop build is stopping"));
    child = spawn(command, args, options);
    child.once("error", reject);
    child.once("close", (code, signal) => {
      child = undefined;
      if (code !== 0 || stopping)
        reject(new Error(`${command} exited with ${signal || code}`));
      else resolve();
    });
  });
}

function copy(source, destination) {
  const stat = fs.lstatSync(source);
  if (stat.isSymbolicLink()) throw new Error(`Refusing symlink in build snapshot: ${source}`);
  if (stat.isDirectory()) {
    fs.mkdirSync(destination, { recursive: true });
    for (const name of fs.readdirSync(source)) {
      if (name !== "bin" && name !== "obj")
        copy(path.join(source, name), path.join(destination, name));
    }
  } else if (stat.isFile()) {
    fs.mkdirSync(path.dirname(destination), { recursive: true });
    fs.copyFileSync(source, destination, fs.constants.COPYFILE_EXCL);
  }
}

async function main() {
  try {
    for (const file of ["apps/dotnet-avalonia/AvaloniaApp", "deploy/docker/avalonia/Dockerfile",
      "deploy/docker/avalonia/start.sh"]) {
      copy(path.join(root, file), path.join(context, file));
    }
    buildStarted = true;
    await run("podman", ["build", "--pull=never", "--network=none", "--cpu-period=100000", "--cpu-quota=200000",
      "--memory=2g", "--label", `rag-e2e-owner=${owner}`, "-t", image,
      "-f", path.join(context, "deploy/docker/avalonia/Dockerfile"), context],
    { stdio: "inherit" });
    await run(process.execPath, [path.join(__dirname, "avalonia-novnc-e2e.cjs")],
      { stdio: ["inherit", "inherit", "inherit", "ipc"], env: { ...process.env, RAG_E2E_IMAGE: image } });
  } catch (error) {
    console.error(error.message);
    if (!process.exitCode) process.exitCode = 1;
  } finally {
    if (buildStarted) {
      try {
        const exists = spawnSync("podman", ["image", "exists", image]);
        if (exists.error) throw exists.error;
        if (exists.status === 0) {
          const info = JSON.parse(execFileSync("podman", ["image", "inspect", image], { encoding: "utf8" }))[0];
          if (info.Config.Labels["rag-e2e-owner"] !== owner) throw new Error("Image ownership mismatch");
          execFileSync("podman", ["image", "rm", info.Id], { stdio: "inherit", timeout: 60000 });
        } else if (exists.status !== 1) throw new Error(`Image lookup failed: ${exists.status}`);
      } catch (error) {
        console.error(`Image cleanup failed: ${error.message}`);
        process.exitCode = 1;
      }
    }
    try {
      fs.rmSync(context, { recursive: true });
    } catch (error) {
      console.error(`Build-context cleanup failed: ${error.message}`);
      process.exitCode = 1;
    }
  }
}

main();
