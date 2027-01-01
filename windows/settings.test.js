"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { desktopSettings, title } = require("./settings");

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "Bili 时光机-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const link = path.join(root, title + ".lnk");
  const shell = {
    readShortcutLink: (file) => JSON.parse(fs.readFileSync(file, "utf8")),
    writeShortcutLink(file, mode, options) {
      assert.equal(mode, fs.existsSync(file) ? "replace" : "create");
      fs.writeFileSync(file, JSON.stringify(options));
      return true;
    },
  };
  const create = (name = "BiliTimeMachine.exe") => desktopSettings({
    shell, privateDir: root, startup: root, executable: path.join(root, name),
    args: "--silent-start", icon: path.join(root, "tray.ico"),
  });
  return { link, create, shell };
}

test("silent startup and tray default to on and persist independently", (t) => {
  const { link, create, shell } = fixture(t);
  const state = create();
  assert.deepEqual(state.options, { tray: true, autostart: true, warning: "" });
  assert.equal(shell.readShortcutLink(link).args, "--silent-start");
  state.update("autostart", false);
  assert.equal(fs.existsSync(link), false);
  assert.deepEqual(create().options, { tray: true, autostart: false, warning: "" });
  state.update("tray", false);
  state.update("autostart", true);
  assert.deepEqual(create().options, { tray: false, autostart: true, warning: "" });
});

test("refresh moved paths but respect a manually removed shortcut", (t) => {
  const { link, create, shell } = fixture(t);
  create();
  create("moved.exe");
  assert.equal(path.basename(shell.readShortcutLink(link).target), "moved.exe");
  fs.unlinkSync(link);
  assert.equal(create().options.autostart, false);
});

test("never overwrite or remove an unrelated shortcut", (t) => {
  const { link, create } = fixture(t);
  const foreign = JSON.stringify({ description: "Other app" });
  fs.writeFileSync(link, foreign);
  const state = create();
  assert.ok(state.options.warning);
  assert.throws(() => state.update("autostart", true));
  assert.throws(() => state.update("autostart", false));
  assert.equal(fs.readFileSync(link, "utf8"), foreign);
});

test("reject unknown options and non-boolean values", (t) => {
  const state = fixture(t).create();
  assert.throws(() => state.update("executable", false));
  assert.throws(() => state.update("tray", "false"));
  assert.throws(() => state.update("autostart", null));
  assert.equal(state.options.tray, true);
  assert.equal(state.options.autostart, true);
});
