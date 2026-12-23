import { MACHINE } from "./machine.mjs";
import { Keys } from "./keys.mjs";

// next to this file, wherever that is: each build has a directory of its own
const here = (path) => new URL(path, import.meta.url).href;

const $ = (id) => document.getElementById(id);
const screen = $("screen");
const paint = screen.getContext("2d", { alpha: false });
const LAYOUTS = { us: "English (US)", gb: "English (UK)", de: "Deutsch", ch: "Schweiz", fr: "Français", be: "België / Belgique",
  es: "Español", it: "Italiano", pt: "Português", br: "Português (Brasil)", nl: "Nederlands", dk: "Dansk", no: "Norsk", se: "Svenska",
  fi: "Suomi", pl: "Polski", cz: "Čeština" };
const BY_LANGUAGE = { "en-GB": "gb", "pt-BR": "br", "de-CH": "ch", "fr-CH": "ch", "fr-BE": "be", "nl-BE": "be", en: "us", da: "dk", sv: "se", cs: "cz", nb: "no", nn: "no" };

let kernel; // the unkernel module
let vm;

// --- starting ---------------------------------------------------------------

const status = (text) => { $("status").textContent = text; };

// The server sends it brotli-compressed and the browser unpacks it on the way,
// so what arrives is counted against the unpacked size.
async function download(url, size, onPart) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  const all = new Uint8Array(size);
  let got = 0;
  for (const reader = response.body.getReader(); ;) {
    const { done, value } = await reader.read();
    if (done) break;
    all.set(value, got);
    got += value.length;
    onPart(got / size);
  }
  if (got !== size) throw new Error("The download was cut short");
  return all;
}

async function start() {
  $("start").hidden = true;
  $("progress").hidden = false;
  const times = {};
  const from = performance.now();
  const mark = (name) => { times[name] = Math.round(performance.now() - from); };
  try {
    kernel = await import(here("js/web.mjs"));
    const support = await kernel.checkSupport();
    if (!support.ok) throw new Error(`This browser cannot run it: ${support.problems.join("; ")}`);
    status("Downloading the desktop…");
    const about = await fetch(here("os/desktop.json")).then((r) => r.json());
    const saved = await download(here("os/desktop.snap"), about.saved, (part) => { $("progress").value = part; });
    mark("downloaded");
    status("Starting…");
    $("progress").removeAttribute("value");
    vm = await kernel.createKernel({
      ...MACHINE,
      distro: { kind: "http", url: here("os/desktop.erofs"), sha256: about.disk },
      restore: kernel.decodeSnapshot(saved),
      transferRestore: true,
      log: (line) => console.debug(line),
    });
    mark("running");
    requestAnimationFrame(draw);
    vm.exited.then(() => stopped("The desktop has shut down."));
    setLayout($("layout").value);
    $("cover").hidden = true;
    window.ashlar = { vm, drawn: () => drawn, times };
  } catch (error) {
    console.error(error);
    stopped(error.message);
  }
}

function stopped(text) {
  letGo();
  vm = undefined;
  status(text);
  $("cover").hidden = false;
  $("progress").hidden = true;
  $("start").hidden = false;
  $("start").textContent = "Start again";
}

// --- the screen -------------------------------------------------------------

// Two buffers, so a new frame can be told from the one on the page: drawing
// the same picture sixty times a second would only drain a battery. For the
// same reason it looks less often once nothing has moved for a while.
let drawn = 0;
let shown, spare;
let changedAt = 0;
let lookedAt = 0;
const awake = () => { changedAt = performance.now(); };

function draw(now) {
  if (!vm) return;
  requestAnimationFrame(draw);
  if (now - changedAt > 2000 && now - lookedAt < 100) return;
  lookedAt = now;
  const frame = vm.frame(spare?.data);
  if (!frame) return;
  spare = frame;
  if (shown && same(shown, frame)) return;
  [shown, spare] = [frame, shown];
  awake();
  if (screen.width !== frame.width || screen.height !== frame.height) {
    screen.width = frame.width;
    screen.height = frame.height;
  }
  paint.putImageData(new ImageData(frame.data, frame.width, frame.height), 0, 0);
  drawn++;
}
function same(a, b) {
  if (a.width !== b.width || a.height !== b.height) return false;
  const x = new Uint32Array(a.data.buffer, a.data.byteOffset, a.data.length / 4);
  const y = new Uint32Array(b.data.buffer, b.data.byteOffset, x.length);
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

// --- the keyboard: caught by a click, let go by Ctrl+Alt ----------------------

let caught = false;
const keys = new Keys({
  send: (code, down) => {
    const key = kernel.domCodeToLinux(code);
    awake();
    if (key) vm?.evdev.key(key, down);
  },
  letGo,
  onSticky: (on) => $("super").setAttribute("aria-pressed", String(on)),
});

function hint() {
  $("hint").textContent = !caught ? "Click the desktop to use your keyboard in it"
    : document.fullscreenElement ? "Keyboard is in the desktop. Ctrl+Alt lets go, holding Esc leaves full screen"
    : "Keyboard is in the desktop. Press Ctrl+Alt to let go";
  document.body.classList.toggle("caught", caught);
}
function catchKeys() {
  if (!vm || caught) return;
  caught = true;
  hint();
}
function letGo() {
  keys.reset();
  vm?.evdev.releaseAll();
  caught = false;
  hint();
}

addEventListener("keydown", (e) => {
  if (!caught) {
    // reachable without a mouse, and Tab still passes through until then
    if (e.target === screen && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); catchKeys(); }
    return;
  }
  e.preventDefault();
  if (!e.repeat) keys.down(e.code, e);
}, { capture: true });
addEventListener("keyup", (e) => {
  if (!caught) return;
  e.preventDefault();
  keys.up(e.code);
}, { capture: true });
screen.addEventListener("blur", letGo);
addEventListener("blur", letGo);
document.addEventListener("visibilitychange", () => { if (document.hidden) letGo(); });

$("alt").addEventListener("change", (e) => { keys.reset(); keys.altIsSuper = e.target.checked; });
// Buttons that act on the desktop must not take the keyboard from it.
for (const id of ["super", "full"]) $(id).addEventListener("pointerdown", (e) => e.preventDefault());
$("super").addEventListener("click", () => {
  if (!vm) return;
  screen.focus();
  catchKeys();
  keys.setSticky(!keys.sticky);
});

// --- the pointer: never caught ------------------------------------------------

const BUTTONS = { 0: 272, 1: 274, 2: 273 };
function point(e) {
  awake();
  const box = screen.getBoundingClientRect();
  vm?.evdev.moveTo((e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height);
}
screen.addEventListener("pointermove", point);
screen.addEventListener("pointerdown", (e) => {
  if (!vm) return;
  screen.setPointerCapture(e.pointerId); // a drag may leave the desktop
  screen.focus();
  catchKeys();
  point(e);
  vm.evdev.tabletButton(BUTTONS[e.button], true);
});
for (const type of ["pointerup", "pointercancel"]) {
  screen.addEventListener(type, (e) => {
    point(e);
    for (const button of e.button >= 0 ? [e.button] : [0, 1, 2]) vm?.evdev.tabletButton(BUTTONS[button], false);
  });
}
screen.addEventListener("contextmenu", (e) => e.preventDefault());
let scrolled = 0;
screen.addEventListener("wheel", (e) => {
  e.preventDefault();
  awake();
  scrolled += e.deltaMode === 1 ? e.deltaY * 40 : e.deltaY;
  const clicks = Math.trunc(scrolled / 100);
  if (clicks) { vm?.evdev.tabletWheel(-clicks); scrolled -= clicks * 100; }
}, { passive: false });

// --- full screen, where the browser can hand over Super too --------------------

$("full").addEventListener("click", async () => {
  if (document.fullscreenElement) { await document.exitFullscreen(); return; }
  // Firefox and Safari take the option; Chromium has a call of its own.
  await document.documentElement.requestFullscreen({ keyboardLock: "browser", navigationUI: "hide" });
  await navigator.keyboard?.lock?.().catch(() => {});
  screen.focus();
  catchKeys();
});
document.addEventListener("fullscreenchange", () => {
  if (!document.fullscreenElement) navigator.keyboard?.unlock?.();
  $("full").textContent = document.fullscreenElement ? "Leave full screen" : "Full screen";
  hint();
});

// --- the keyboard layout --------------------------------------------------------

function setLayout(layout) {
  if (!(layout in LAYOUTS)) return;
  vm?.exec("sh", ["-c", `SWAYSOCK=$(ls /run/user/1000/sway-ipc.*) swaymsg input type:keyboard xkb_layout ${layout}`], { user: "ashlar" })
    .catch((error) => console.warn("layout", error));
}
for (const [value, name] of Object.entries(LAYOUTS)) $("layout").add(new Option(name, value));
const language = navigator.language;
const guess = BY_LANGUAGE[language] ?? BY_LANGUAGE[language.split("-")[0]] ?? language.split("-")[0];
$("layout").value = guess in LAYOUTS ? guess : "us";
$("layout").addEventListener("change", (e) => setLayout(e.target.value));

$("start").addEventListener("click", start);
hint();
