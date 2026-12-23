// Boot the disk once, wait for the desktop to settle, and save the machine.
import { readFile, writeFile } from "node:fs/promises";
import { brotliCompressSync, constants } from "node:zlib";
import { MACHINE } from "./page/machine.mjs";

const { createKernel, encodeSnapshot } = await import("/work/js/node.mjs");
const started = Date.now();
const say = (...words) => console.error(((Date.now() - started) / 1000).toFixed(1), ...words);

const sha256 = (await readFile("/work/out/desktop.sha256", "utf8")).trim();
const vm = await createKernel({
  ...MACHINE,
  distro: { kind: "file", path: "/work/out/desktop.erofs", readOnly: true, sha256 },
  log: (line) => say(line),
});
const sh = (script) => vm.exec("sh", ["-c", script], { user: "root" });
const log = async () => (await sh("cat /run/session.log")).stdout;

say("booted");
for (;;) {
  await new Promise((r) => setTimeout(r, 2000));
  if ((await sh("test -e /run/user/1000/ready && echo yes")).stdout.trim() === "yes") break;
  if (Date.now() - started > 420_000) {
    console.error(await log());
    throw new Error("the desktop was not ready within seven minutes");
  }
}
await writeFile("/work/out/session.log", await log());
say("ready;", vm.stats().cpus, "cpus; input", JSON.stringify(vm.evdev.state), "screen", !!(await vm.readFrame()));

// Freed memory keeps what was in it, and the snapshot would carry some of that
// along. Overwritten with zeros, it compresses to nothing.
await sh(`head -c $(awk '/^MemFree/{print int($2 * 0.9)}' /proc/meminfo)K /dev/zero | tail -c +0 | tail >/dev/null`);

// Without the files it has read, which the page fetches again as needed.
// Keeping them made the download four times larger and new terminals no faster.
const saved = encodeSnapshot(await vm.snapshot({ stop: true, dropCaches: true }));
const packed = brotliCompressSync(saved, { params: {
  [constants.BROTLI_PARAM_QUALITY]: process.env.FAST ? 5 : 11,
  [constants.BROTLI_PARAM_LGWIN]: 24,
  [constants.BROTLI_PARAM_SIZE_HINT]: saved.length,
} });
await writeFile("/work/out/desktop.snap.br", packed);
await writeFile("/work/out/desktop.json", JSON.stringify({ disk: sha256, saved: saved.length }));
say(`saved ${(saved.length / 1e6).toFixed(0)} MB, ${(packed.length / 1e6).toFixed(1)} MB compressed`);
process.exit(0);
