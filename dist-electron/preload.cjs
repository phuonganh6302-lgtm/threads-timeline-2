// electron/preload.ts
var import_electron = require("electron");
var bridge = {
  isElectron: true,
  platform: process.platform,
  getAppInfo: () => import_electron.ipcRenderer.invoke("desktop:get-app-info"),
  selectDirectory: (options) => import_electron.ipcRenderer.invoke("desktop:select-directory", options ?? {}),
  selectFile: (options) => import_electron.ipcRenderer.invoke("desktop:select-file", options),
  saveXmlDialog: (options) => import_electron.ipcRenderer.invoke("desktop:save-xml", options ?? {}),
  openFolder: (folderPath) => import_electron.ipcRenderer.invoke("desktop:open-folder", folderPath),
  getPreferences: () => import_electron.ipcRenderer.invoke("desktop:get-preferences"),
  savePreferences: (patch) => import_electron.ipcRenderer.invoke("desktop:save-preferences", patch)
};
import_electron.contextBridge.exposeInMainWorld("desktopBridge", bridge);
