import assert from "node:assert/strict";
import { test } from "node:test";
import { Keys } from "../page/keys.mjs";

function setup() {
  const sent = [];
  let gone = 0;
  const keys = new Keys({ send: (code, down) => sent.push((down ? "+" : "-") + code), letGo: () => gone++ });
  return { keys, sent, gone: () => gone };
}

test("Ctrl+Alt alone lets go, and leaves nothing held", () => {
  const { keys, sent, gone } = setup();
  keys.down("ControlLeft"); keys.down("AltLeft"); keys.up("AltLeft");
  assert.equal(gone(), 1);
  assert.deepEqual(sent, ["+ControlLeft", "+AltLeft", "-ControlLeft", "-AltLeft"]);
});

test("Ctrl+Alt+T is a shortcut for the desktop, not a way out", () => {
  const { keys, gone } = setup();
  for (const k of ["ControlLeft", "AltLeft", "KeyT"]) keys.down(k);
  for (const k of ["KeyT", "AltLeft", "ControlLeft"]) keys.up(k);
  assert.equal(gone(), 0);
});

test("AltGr, which Windows sends as Ctrl+Alt, types its character", () => {
  const { keys, gone } = setup();
  keys.down("ControlLeft"); keys.down("AltRight"); keys.down("KeyQ");
  keys.up("KeyQ"); keys.up("ControlLeft"); keys.up("AltRight");
  keys.down("ControlLeft"); keys.down("AltRight"); keys.up("ControlLeft"); keys.up("AltRight");
  assert.equal(gone(), 0);
});

test("Alt can stand in for Super, and still lets go with Ctrl", () => {
  const { keys, sent, gone } = setup();
  keys.altIsSuper = true;
  keys.down("AltLeft"); keys.down("Enter"); keys.up("Enter"); keys.up("AltLeft");
  assert.deepEqual(sent, ["+MetaLeft", "+Enter", "-Enter", "-MetaLeft"]);
  keys.down("ControlLeft"); keys.down("AltLeft"); keys.up("ControlLeft");
  assert.equal(gone(), 1);
});

test("the Super button holds for one key", () => {
  const { keys, sent } = setup();
  keys.setSticky(true); keys.down("KeyD"); keys.up("KeyD"); keys.down("KeyA");
  assert.deepEqual(sent, ["+MetaLeft", "+KeyD", "-KeyD", "-MetaLeft", "+KeyA"]);
});

test("a Super release the system kept does not stick", () => {
  const { keys, sent } = setup();
  keys.down("MetaLeft", { metaKey: true });
  keys.down("KeyA", { metaKey: false });
  assert.deepEqual(sent, ["+MetaLeft", "-MetaLeft", "+KeyA"]);
});

test("a repeated key is sent once", () => {
  const { keys, sent } = setup();
  keys.down("KeyA"); keys.down("KeyA"); keys.up("KeyA");
  assert.deepEqual(sent, ["+KeyA", "-KeyA"]);
});
