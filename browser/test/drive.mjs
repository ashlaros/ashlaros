// Drive the page in a real browser, as a visitor would: start it, type,
// click, let go. node browser/test/drive.mjs URL OUT_DIR
//
// Needs chromium, and nothing else: it speaks the DevTools protocol over the
// WebSocket node already has.
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [url, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const profile = mkdtempSync(join(tmpdir(), "ashlar-drive-"));
const port = 9300 + Math.floor(Math.random() * 600);
const browser = spawn(process.env.CHROMIUM ?? "chromium", ["--headless=new", "--no-first-run", "--window-size=1400,900",
  `--user-data-dir=${profile}`, `--remote-debugging-port=${port}`, "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let failed = 0;
try {
  let target;
  for (let i = 0; i < 80 && !target; i++) {
    await sleep(250);
    target = await fetch(`http://127.0.0.1:${port}/json`).then((r) => r.json()).then((l) => l.find((t) => t.type === "page"), () => undefined);
  }
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => { socket.onopen = r; });
  let id = 0;
  const waiting = new Map();
  const errors = [];
  socket.onmessage = ({ data }) => {
    const m = JSON.parse(data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description);
    waiting.get(m.id)?.(m.result ?? m);
  };
  const call = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); socket.send(JSON.stringify({ id, method, params })); });
  const run = async (expression) => {
    const r = await call("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description);
    return r.result.value;
  };
  const shot = async (name) => writeFileSync(join(out, `${name}.png`), Buffer.from((await call("Page.captureScreenshot")).data, "base64"));
  const until = async (what, expression, seconds) => {
    const from = Date.now();
    while (Date.now() - from < seconds * 1000) {
      if (await run(expression)) { console.log(`ok    ${what} (${((Date.now() - from) / 1000).toFixed(1)} s)`); return true; }
      await sleep(100);
    }
    console.log(`FAIL  ${what} (gave up after ${seconds} s)`);
    failed++;
    return false;
  };
  // DevTools wants the bits: Alt 1, Ctrl 2, Meta 4, Shift 8
  const press = async (code, key, modifiers = 0) => {
    await call("Input.dispatchKeyEvent", { type: "keyDown", code, key, modifiers });
    await call("Input.dispatchKeyEvent", { type: "keyUp", code, key, modifiers });
  };
  const hold = (type, code, key, modifiers) => call("Input.dispatchKeyEvent", { type, code, key, modifiers });
  const type = async (text) => { for (const c of text) await press(c === " " ? "Space" : `Key${c.toUpperCase()}`, c); };
  const guest = (script) => `ashlar.vm.exec("sh", ["-c", ${JSON.stringify(`export SWAYSOCK=$(ls /run/user/1000/sway-ipc.*); ${script}`)}], { user: "ashlar" }).then((r) => r.stdout.trim())`;
  const windows = guest(`swaymsg -t get_tree | jq '[.. | select(.pid? and .type == "con")] | length'`);
  const caught = `document.body.classList.contains("caught")`;

  await call("Runtime.enable");
  await call("Page.enable");
  await call("Page.navigate", { url });
  await sleep(1000);
  await shot("0-cover");
  await run(`document.getElementById("layout").value = "us"; document.getElementById("start").click()`);
  if (!await until("the desktop starts", `!!window.ashlar`, 60)) {
    console.log(await run(`document.getElementById("status").textContent`));
    throw new Error("nothing to test");
  }
  console.log("      ", JSON.stringify(await run(`ashlar.times`)));
  await until("its picture is on the page", `ashlar.drawn() > 0`, 20);
  await sleep(1500);
  await shot("1-started");

  const box = await run(`(({ left, top, width, height }) => ({ left, top, width, height }))(document.getElementById("screen").getBoundingClientRect())`);
  const at = (x, y) => ({ x: box.left + (x / 1280) * box.width, y: box.top + (y / 720) * box.height });
  const click = async (x, y) => {
    await call("Input.dispatchMouseEvent", { type: "mouseMoved", ...at(x, y) });
    await call("Input.dispatchMouseEvent", { type: "mousePressed", button: "left", clickCount: 1, ...at(x, y) });
    await call("Input.dispatchMouseEvent", { type: "mouseReleased", button: "left", clickCount: 1, ...at(x, y) });
  };

  await click(600, 400);
  await until("a click catches the keyboard", caught, 5);
  await type("touch typed");
  await press("Enter", "Enter");
  await until("typing reaches the terminal", guest("test -e /home/ashlar/typed && echo yes") + `.then((r) => r === "yes")`, 20);

  const before = Number(await run(windows));
  await hold("keyDown", "MetaLeft", "Meta", 4);
  await press("Enter", "Enter", 4);
  await hold("keyUp", "MetaLeft", "Meta", 0);
  await until("Super+Enter opens a terminal", `${windows}.then((n) => n > ${before})`, 30);
  await shot("2-terminal");
  // a prompt is many coloured pixels in the first line of the right half
  const prompt = (x) => `(() => { const d = document.getElementById("screen").getContext("2d").getImageData(${x}, 32, 200, 40).data;
    const seen = new Set(); for (let i = 0; i < d.length; i += 4) seen.add(d[i] << 16 | d[i + 1] << 8 | d[i + 2]); return seen.size > 20; })()`;
  await until("its prompt appears", prompt(650), 40);
  await shot("2b-prompt");

  await hold("keyDown", "ControlLeft", "Control", 2);
  await hold("keyDown", "AltLeft", "Alt", 3);
  await hold("keyUp", "AltLeft", "Alt", 2);
  await hold("keyUp", "ControlLeft", "Control", 0);
  await until("Ctrl+Alt lets go", `!${caught}`, 5);
  await type("lost");
  await click(600, 400);
  await until("another click catches it again", caught, 5);
  await run(`document.getElementById("screen").blur()`);
  await until("leaving the desktop lets go", `!${caught}`, 5);

  // how long from a key press until the picture changes
  await click(300, 400);
  await sleep(1500);
  const waits = [];
  for (let i = 0; i < 15; i++) {
    const seen = await run(`ashlar.drawn()`);
    const from = performance.now();
    await press("KeyX", "x");
    while (await run(`ashlar.drawn()`) === seen && performance.now() - from < 3000);
    waits.push(performance.now() - from);
    await sleep(250);
  }
  waits.sort((a, b) => a - b);
  console.log(`      key to picture: middle ${waits[7].toFixed(0)} ms, worst ${waits[14].toFixed(0)} ms`);
  await shot("4-end");

  // a click on the bar's own menu button, to prove the pointer lands where it points
  await click(16, 15);
  await until("the menu opens from the bar", guest(`pgrep -x fuzzel >/dev/null && echo yes`) + `.then((r) => r === "yes")`, 20);
  await sleep(4000);
  await shot("5-menu");
  await press("Escape", "Escape");
  await hold("keyDown", "MetaLeft", "Meta", 4);
  await press("Digit2", "2", 4);
  await hold("keyUp", "MetaLeft", "Meta", 0);
  // the mark on the wallpaper is light, and the empty desktop is not
  await until("Super+2 shows an empty workspace with the wallpaper", `(() => { const d = document.getElementById("screen").getContext("2d").getImageData(940, 400, 280, 200).data;
    let light = 0; for (let i = 0; i < d.length; i += 4) light += d[i] > 200; return light > 5000; })()`, 20);
  await shot("6-wallpaper");
  if (errors.length) { failed++; console.log("FAIL  errors on the page:", errors.join("\n")); }
} finally {
  browser.kill();
  await sleep(500);
  rmSync(profile, { recursive: true, force: true, maxRetries: 5 });
}
process.exit(failed ? 1 : 0);
