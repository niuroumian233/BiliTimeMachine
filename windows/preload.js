"use strict";

const { contextBridge, ipcRenderer } = require("electron");

if (window.location.origin === "http://127.0.0.1:17861" && window.location.pathname === "/") {
  contextBridge.exposeInMainWorld("biliDesktop", {
    settings: (key, enabled) => ipcRenderer.invoke("desktop-settings", key, enabled),
  });
}
