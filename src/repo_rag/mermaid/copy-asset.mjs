import { copyFile, mkdir } from "node:fs/promises";

const source = new URL("node_modules/mermaid/dist/mermaid.min.js", import.meta.url);
const destination = new URL("../static/mermaid.min.js", import.meta.url);

await mkdir(new URL("../static/", import.meta.url), { recursive: true });
await copyFile(source, destination);
