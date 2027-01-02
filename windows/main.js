"use strict";

const { app, BrowserWindow, dialog, ipcMain, Menu, session, shell, Tray } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");
const { desktopSettings, title } = require("./settings");

const origin = "http://127.0.0.1:17861";
const privateDir = path.join(process.env.LOCALAPPDATA, "BiliTimeMachine");
const icon = app.isPackaged ? path.join(__dirname, "tray.ico") : path.join(__dirname, "../static/tray.ico");
let dashboard, tray, prefs, backend, attachedTimer;
let ready = false, stopping = false, quitting = false;
let showOnReady = !process.argv.includes("--silent-start");

function local(url) {
  return URL.canParse(url) && new URL(url).origin === origin;
}

function openLink(url) {
  if (!URL.canParse(url)) return;
  const { protocol, hostname, href } = new URL(url);
  const project = "https://github.com/niuroumian233/BiliTimeMachine";
  const github = [project, project + "/releases", project + "/releases/latest"].includes(href);
  if (github || (protocol === "https:" && (hostname === "bilibili.com" || hostname.endsWith(".bilibili.com"))))
    shell.openExternal(url).catch(() => {});
}

function showDashboard() {
  showOnReady = true;
  if (!ready) return;
  if (!dashboard || dashboard.isDestroyed()) {
    dashboard = new BrowserWindow({
      width: 1240, height: 860, minWidth: 560, minHeight: 440,
      title, icon, show: false, backgroundColor: "#f6f8fa",
      webPreferences: {
        preload: path.join(__dirname, "preload.js"),
        contextIsolation: true, sandbox: true, nodeIntegration: false,
      },
    });
    dashboard.once("ready-to-show", () => dashboard.show());
    dashboard.on("minimize", () => {
      if (tray) dashboard.hide();
    });
    dashboard.on("close", (event) => {
      if (quitting) return;
      event.preventDefault();
      if (tray) dashboard.hide();
      else stop();
    });
    dashboard.loadURL(origin);
  } else {
    if (dashboard.isMinimized()) dashboard.restore();
    dashboard.show();
    dashboard.focus();
  }
}

function updateTray() {
  if (prefs.options.tray && !tray) {
    tray = new Tray(icon);
    tray.setToolTip(title);
    tray.setContextMenu(Menu.buildFromTemplate([
      { label: "打开控制台", click: showDashboard },
      { type: "separator" },
      { label: "退出" + title, click: stop },
    ]));
    tray.on("click", showDashboard);
  } else if (!prefs.options.tray && tray) {
    tray.destroy();
    tray = null;
    if (dashboard && !dashboard.isVisible()) showDashboard();
  }
}

async function running() {
  let response;
  try {
    response = await fetch(origin + "/api/state", { signal: AbortSignal.timeout(3000) });
  } catch (err) {
    if (err.cause?.code === "ECONNREFUSED") return false;
    throw err;
  }
  const data = await response.json();
  if (!response.ok || !data.cfg || !data.library_path || !data.updates)
    throw Error("端口 17861 已被其他程序占用");
  return true;
}

async function startService() {
  if (await running()) {
    // Support a running source checkout without starting another scheduler.
    attachedTimer = setInterval(async () => {
      if (!stopping && !(await running().catch(() => true))) finish();
    }, 4000);
    return;
  }
  const base = path.resolve(__dirname, "..");
  const command = app.isPackaged
    ? path.join(process.resourcesPath, "BiliService", "BiliService.exe")
    : path.join(base, ".venv-win", "Scripts", "python.exe");
  const log = fs.openSync(path.join(privateDir, "server.log"), "a");
  try {
    backend = spawn(command, app.isPackaged ? [] : [path.join(base, "app.py")], {
      windowsHide: true, stdio: ["ignore", log, log], env: { ...process.env, PYTHONUTF8: "1" },
    });
  } finally {
    fs.closeSync(log);
  }
  let error;
  backend.once("error", (err) => { error = err; });
  backend.once("exit", (code) => {
    if (!ready) return;
    if (code && !stopping) dialog.showErrorBox(title, "后台服务异常退出，请检查 server.log");
    finish();
  });
  for (let i = 0; i < 180; i++) {
    await delay(200);
    if (error) throw error;
    if (backend.exitCode !== null) break;
    if (await running()) return;
  }
  throw Error("启动失败，请检查 " + path.join(privateDir, "server.log"));
}

function finish() {
  quitting = true;
  clearInterval(attachedTimer);
  tray?.destroy();
  app.quit();
}

async function stop() {
  if (stopping || !ready) return;
  stopping = true;
  try {
    const response = await fetch(origin + "/api/shutdown", {
      method: "POST", headers: { Origin: origin, "X-Shicang": "1" }, body: "{}",
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) throw Error((await response.json()).error || "请等待当前任务结束");
    finish();
  } catch (err) {
    stopping = false;
    if (!(await running().catch(() => true))) return finish();
    dialog.showMessageBox({ type: "info", title, message: err.message });
  }
}

async function start() {
  Menu.setApplicationMenu(null);
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
  app.on("web-contents-created", (_event, contents) => {
    contents.on("will-navigate", (event) => {
      const url = event.url;
      if (!local(url)) {
        event.preventDefault();
        openLink(url);
      }
    });
    contents.setWindowOpenHandler(({ url }) => {
      if (!local(url)) {
        openLink(url);
        return { action: "deny" };
      }
      return {
        action: "allow",
        overrideBrowserWindowOptions: {
          width: 1120, height: 800, icon, show: true,
          webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false },
        },
      };
    });
  });
  await startService();
  prefs = desktopSettings({
    shell, privateDir, icon, executable: process.execPath,
    startup: path.join(process.env.APPDATA, "Microsoft", "Windows", "Start Menu", "Programs", "Startup"),
    args: app.isPackaged ? "--silent-start" : '"' + __dirname + '" --silent-start',
  });
  ipcMain.handle("desktop-settings", (event, key, enabled) => {
    if (event.sender !== dashboard?.webContents || event.senderFrame !== event.sender.mainFrame
        || !local(event.senderFrame.url) || new URL(event.senderFrame.url).pathname !== "/")
      throw Error("仅允许主窗口修改设置");
    if (key !== undefined) {
      prefs.update(key, enabled);
      updateTray();
    }
    return prefs.options;
  });
  ready = true;
  updateTray();
  if (showOnReady) showDashboard();
}

app.setName(title);
app.setAppUserModelId("BiliTimeMachine.Desktop");
const userData = path.join(privateDir, "DesktopUI");
fs.mkdirSync(userData, { recursive: true });
app.setPath("userData", userData);
app.setPath("sessionData", userData);
if (!app.requestSingleInstanceLock() || process.argv.includes("--stop")) {
  app.quit();
} else {
  app.on("second-instance", (_event, argv) => {
    if (argv.includes("--stop")) stop();
    else if (!argv.includes("--silent-start")) showDashboard();
  });
  app.on("window-all-closed", () => {});
  app.whenReady().then(start).catch((err) => {
    dialog.showErrorBox(title, err.message);
    finish();
  });
}
