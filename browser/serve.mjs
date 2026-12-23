// Serve the page locally: node browser/serve.mjs WORK [PORT]
//
// The two cross-origin headers are what lets the machine run on more than one
// processor; the live site has to send them for this page too.
import { createReadStream, existsSync, statSync } from "node:fs";
import http from "node:http";
import { dirname, extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";

const work = process.argv[2];
const port = Number(process.argv[3] ?? 8930);
const page = join(dirname(fileURLToPath(import.meta.url)), "page");
const types = { ".html": "text/html", ".css": "text/css", ".mjs": "text/javascript", ".wasm": "application/wasm", ".md": "text/plain; charset=utf-8" };

let sent = 0;
http.createServer((req, res) => {
  const path = normalize(new URL(req.url, "http://x").pathname);
  let file = path.startsWith("/js/") ? join(work, path)
    : path.startsWith("/os/") ? join(work, "out", path.slice(4))
    : join(page, path === "/" ? "index.html" : path);
  // a .br next to a file, or instead of it, is sent as its compressed form
  const type = types[extname(file)] ?? "application/octet-stream";
  const packed = !req.headers.range && existsSync(`${file}.br`);
  if (packed) file += ".br";
  let size;
  try {
    const s = statSync(file);
    if (!s.isFile()) throw new Error("not a file");
    size = s.size;
  } catch {
    res.writeHead(404).end();
    return;
  }
  const headers = {
    "content-type": type,
    ...(packed && { "content-encoding": "br" }),
    "accept-ranges": "bytes",
    "cache-control": "no-cache",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-embedder-policy": "require-corp",
  };
  const range = /^bytes=(\d+)-(\d*)$/.exec(req.headers.range ?? "");
  const start = range ? Number(range[1]) : 0;
  const end = range?.[2] ? Math.min(Number(range[2]), size - 1) : size - 1;
  if (range) headers["content-range"] = `bytes ${start}-${end}/${size}`;
  headers["content-length"] = end - start + 1;
  res.writeHead(range ? 206 : 200, headers);
  sent += end - start + 1;
  console.log(`${(sent / 1e6).toFixed(1)} MB so far, ${path}${range ? ` ${start}-${end}` : ""}`);
  if (req.method === "HEAD") res.end();
  else createReadStream(file, { start, end }).pipe(res);
}).listen(port, "127.0.0.1", () => console.log(`http://localhost:${port}/`));
