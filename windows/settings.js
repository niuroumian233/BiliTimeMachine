"use strict";

const fs = require("node:fs");
const path = require("node:path");

const title = "Bili时光机";
const description = "BiliTimeMachine · 登录后静默启动";

function desktopSettings({ shell, startup, privateDir, executable, args, icon }) {
  const file = path.join(privateDir, "desktop.json");
  const link = path.join(startup, title + ".lnk");
  const first = !fs.existsSync(file);
  const options = { tray: true, autostart: false, warning: "" };

  function setTray(enabled) {
    fs.writeFileSync(file + ".tmp", JSON.stringify({ tray: enabled }));
    fs.renameSync(file + ".tmp", file);
    options.tray = enabled;
  }

  function setStartup(enabled) {
    const current = fs.existsSync(link) ? shell.readShortcutLink(link) : null;
    if (current && current.description !== description) throw Error("启动目录存在同名快捷方式");
    if (enabled) {
      const details = {
        target: executable, cwd: path.dirname(executable), args, description, icon, iconIndex: 0,
      };
      if (!current || current.target !== executable || current.args !== args || current.icon !== icon) {
        if (!shell.writeShortcutLink(link, current ? "replace" : "create", details))
          throw Error("无法保存启动项");
      }
    } else if (current) {
      fs.unlinkSync(link);
    }
    options.autostart = enabled;
    options.warning = "";
  }

  try {
    if (first) setTray(true);
    else options.tray = JSON.parse(fs.readFileSync(file, "utf8")).tray !== false;
    // If the user manually deleted the shortcut, leave it disabled.
    setStartup(first || fs.existsSync(link));
  } catch {
    options.warning = "无法读取或设置启动项，请检查本机启动文件夹和应用数据目录。";
  }

  function update(key, enabled) {
    if (typeof enabled !== "boolean") throw Error("无效的设置值");
    if (key === "tray") setTray(enabled);
    else if (key === "autostart") setStartup(enabled);
    else throw Error("未知设置");
  }
  return { options, update };
}

module.exports = { desktopSettings, title };
