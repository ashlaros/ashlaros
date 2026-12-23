// Decides what each key press means: for the guest, for the page, or "let go".
// Kept free of the page and the machine so it can be tested on its own.

const CTRL = new Set(["ControlLeft", "ControlRight"]);
const ALT = new Set(["AltLeft", "AltRight"]);
const SUPER = new Set(["MetaLeft", "MetaRight"]);
const modifier = (code) => CTRL.has(code) || ALT.has(code) || SUPER.has(code) || code.startsWith("Shift");

export class Keys {
  /** send(code, down) presses a key in the guest; letGo() gives the keyboard back. */
  constructor({ send, letGo, onSticky = () => {} }) {
    this.send = send;
    this.letGo = letGo;
    this.onSticky = onSticky;
    this.altIsSuper = false;
    this.sticky = false;
    this.held = new Map(); // the visitor's key -> the guest's
    this.release = false; // Ctrl+Alt is down and nothing else has been pressed
  }

  down(code, { metaKey = false } = {}) {
    // The visitor's own system may take Super's release for itself.
    if (!metaKey && !SUPER.has(code)) this.#lift((k) => SUPER.has(k));
    if (this.held.has(code)) return;
    const guest = this.altIsSuper && code === "AltLeft" ? "MetaLeft" : code;
    this.held.set(code, guest);
    const some = (set) => [...this.held.keys()].some((k) => set.has(k));
    // Not the right Alt: Windows reports AltGr on its own as Ctrl+Alt.
    this.release = this.held.size === 2 && some(CTRL) && this.held.has("AltLeft");
    this.send(guest, true);
  }

  up(code) {
    if (this.release) {
      this.reset();
      this.letGo();
      return;
    }
    // macOS reports no releases while Command is down, so its release ends all.
    if (SUPER.has(code)) this.#lift(() => true);
    else this.#lift((k) => k === code);
    if (this.sticky && !modifier(code)) this.setSticky(false);
  }

  /** The Super button: held until the next ordinary key. */
  setSticky(on) {
    if (on === this.sticky) return;
    this.sticky = on;
    this.send("MetaLeft", on);
    this.onSticky(on);
  }

  /** Release everything, as when the page loses the keyboard. */
  reset() {
    this.#lift(() => true);
    this.setSticky(false);
    this.release = false;
  }

  #lift(which) {
    for (const [code, guest] of [...this.held]) {
      if (!which(code)) continue;
      this.held.delete(code);
      this.send(guest, false);
    }
  }
}
