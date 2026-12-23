// Which files a visit reads, in the order it reads them. Resume the saved
// desktop, do what visitors do, and after each step ask the kernel which files
// it now holds in memory. Run it again when the desktop changes noticeably; an
// old list only means a few more small downloads.
import { readFile } from "node:fs/promises";
import { brotliDecompressSync } from "node:zlib";
import { MACHINE } from "./page/machine.mjs";

const { createKernel, decodeSnapshot } = await import("/work/js/node.mjs");
const vm = await createKernel({
  ...MACHINE,
  distro: { kind: "file", path: "/work/out/desktop.erofs", readOnly: true, sha256: (await readFile("/work/out/desktop.sha256", "utf8")).trim() },
  restore: decodeSnapshot(new Uint8Array(brotliDecompressSync(await readFile("/work/out/desktop.snap.br")))),
  log: () => {},
});
const run = async (script, user = "root") => (await vm.exec("sh", ["-c", script], { user })).stdout;

// The disk itself, below the visitor's changes.
const disk = (await run("for d in /run/kw-lower/run/* /run/kw-lower/* /run/kw* /run/kw-lower/kw/*; do [ -e $d/usr/lib/kw-image ] && echo $d && break; done")).trim();
if (!disk) throw new Error("cannot find the disk in the machine");
const held = async () => {
  const lines = await run(`cd ${disk} && find . -xdev -type f -size +0 -print0 | xargs -0 fincore -nrb -o RES,FILE 2>/dev/null`);
  return new Map(lines.trim().split("\n").map((l) => l.match(/^(\d+) \.\/(.*)$/)).filter((m) => m && m[1] !== "0").map((m) => [m[2], Number(m[1])]));
};

// Nearly every visitor opens a terminal or the launcher. The rest is fetched
// when it is needed.
const LATER = "settings";
const VISIT = [
  ["a terminal", "footclient", 20],
  ["the launcher", "fuzzel", 12],
  ["settings", "footclient ashlaros-settings-tui", 15],
  ["commands", "footclient zsh -ic 'ls -la; cat .zshrc; git --version; ls /usr/bin | head; uname -a; free -h; df -h; grep x /etc/passwd; ps aux; clear; sleep 1'", 20],
  ["a system monitor", "footclient btop", 10],
  ["the shortcuts help", "/usr/share/sway/scripts/help.sh --toggle", 20],
  ["an editor", "footclient vim .zshrc", 10],
];
let before = await held();
const listed = new Set();
for (const [name, command, seconds] of VISIT) {
  await run(`export XDG_RUNTIME_DIR=/run/user/1000; SWAYSOCK=$(ls /run/user/1000/sway-ipc.*) swaymsg exec "${command.replaceAll('"', '\\"')}"`, "ashlar");
  await new Promise((r) => setTimeout(r, seconds * 1000));
  const now = await held();
  if (name === LATER) console.log("# later");
  const fresh = [...now].filter(([file, bytes]) => bytes > (before.get(file) ?? 0) && !listed.has(file)).map(([file]) => file);
  for (const file of fresh.sort()) {
    listed.add(file);
    console.log(file);
  }
  console.error(`${name}: ${fresh.length} files, ${(fresh.reduce((n, f) => n + now.get(f), 0) / 1e6).toFixed(0)} MB`);
  before = now;
}
process.exit(0);
