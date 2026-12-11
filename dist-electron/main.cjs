var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __getProtoOf = Object.getPrototypeOf;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(
  // If the importer is in node compatibility mode or this is not an ESM
  // file that has been converted to a CommonJS file using a Babel-
  // compatible transform (i.e. "__esModule" has not been set), then set
  // "default" to the CommonJS "module.exports" for node compatibility.
  isNodeMode || !mod || !mod.__esModule ? __defProp(target, "default", { value: mod, enumerable: true }) : target,
  mod
));

// electron/main.ts
var import_electron = require("electron");
var import_node_fs3 = __toESM(require("node:fs"), 1);
var import_node_path3 = __toESM(require("node:path"), 1);

// electron/backendManager.ts
var import_node_child_process = require("node:child_process");
var import_node_fs = __toESM(require("node:fs"), 1);
var import_node_http = __toESM(require("node:http"), 1);
var import_node_path = __toESM(require("node:path"), 1);
var import_node_util = require("node:util");
var execFileAsync = (0, import_node_util.promisify)(import_node_child_process.execFile);
function resolveBackendLaunchSpec(options) {
  const appRoot2 = import_node_path.default.resolve(options.appRoot);
  const host = options.host || "127.0.0.1";
  const port = options.port ?? 0;
  const baseEnv = { ...options.baseEnv ?? process.env };
  const env = {
    ...baseEnv,
    HOST: host,
    PORT: String(port),
    NODE_ENV: options.isDev ? "development" : "production",
    THREADS_APP_ROOT: appRoot2,
    THREADS_USER_DATA_DIR: import_node_path.default.resolve(options.userDataDir),
    THREADS_RUNTIME_CONFIG_PATH: import_node_path.default.resolve(options.runtimeConfigPath)
  };
  if (options.useElectronAsNode !== false) {
    env.ELECTRON_RUN_AS_NODE = "1";
  }
  const command = options.nodeExecPath || process.execPath;
  if (options.isDev) {
    const tsxCli = import_node_path.default.join(appRoot2, "node_modules", "tsx", "dist", "cli.mjs");
    const serverTs = import_node_path.default.join(appRoot2, "server.ts");
    if (!import_node_fs.default.existsSync(tsxCli)) {
      throw new Error(`Development tsx runner not found: ${tsxCli}`);
    }
    if (!import_node_fs.default.existsSync(serverTs)) {
      throw new Error(`Backend TypeScript entry not found: ${serverTs}`);
    }
    return {
      command,
      args: [tsxCli, serverTs],
      env,
      cwd: appRoot2,
      mode: "dev"
    };
  }
  const builtServer = import_node_path.default.join(appRoot2, "dist-server", "server.mjs");
  if (!import_node_fs.default.existsSync(builtServer)) {
    throw new Error(
      `Compiled backend bundle not found: ${builtServer}. Run "npm run build" before starting packaged mode.`
    );
  }
  return {
    command,
    args: [builtServer],
    env,
    cwd: appRoot2,
    mode: "packaged"
  };
}
function probeHealthEndpoint(url, timeoutMs = 1500) {
  return new Promise((resolve) => {
    const req = import_node_http.default.get(url, { timeout: timeoutMs }, (res) => {
      let body = "";
      res.setEncoding("utf-8");
      res.on("data", (chunk) => {
        body += chunk;
      });
      res.on("end", () => {
        if (res.statusCode !== 200) {
          resolve({ ok: false });
          return;
        }
        try {
          const parsed = JSON.parse(body);
          resolve({
            ok: Boolean(parsed.ok),
            pid: typeof parsed.pid === "number" ? parsed.pid : void 0,
            host: typeof parsed.host === "string" ? parsed.host : void 0,
            port: typeof parsed.port === "number" ? parsed.port : void 0
          });
        } catch {
          resolve({ ok: false });
        }
      });
    });
    req.on("timeout", () => {
      req.destroy();
      resolve({ ok: false });
    });
    req.on("error", () => {
      resolve({ ok: false });
    });
  });
}
var BackendManager = class {
  constructor(options) {
    this.child = null;
    this.runningInfo = null;
    this.startingPromise = null;
    this.stopping = false;
    this.recentLogs = [];
    this.options = options;
  }
  getInfo() {
    return this.runningInfo;
  }
  isRunning() {
    return Boolean(this.child && !this.child.killed && this.child.exitCode === null && this.runningInfo);
  }
  pushLog(line) {
    const cleaned = line.trim();
    if (!cleaned) return;
    this.recentLogs.push(cleaned);
    if (this.recentLogs.length > 50) {
      this.recentLogs.shift();
    }
  }
  async start() {
    if (this.isRunning() && this.runningInfo) {
      return this.runningInfo;
    }
    if (this.startingPromise) {
      return this.startingPromise;
    }
    this.stopping = false;
    this.recentLogs = [];
    this.startingPromise = this.spawnAndWaitForHealth();
    try {
      const info = await this.startingPromise;
      this.runningInfo = info;
      return info;
    } finally {
      this.startingPromise = null;
    }
  }
  async spawnAndWaitForHealth() {
    const spec = resolveBackendLaunchSpec(this.options);
    const startupTimeoutMs = this.options.startupTimeoutMs ?? 2e4;
    const child = (0, import_node_child_process.spawn)(spec.command, spec.args, {
      cwd: spec.cwd,
      env: spec.env,
      shell: false,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"]
    });
    if (!child.pid) {
      throw new Error("Failed to spawn Express backend child process.");
    }
    this.child = child;
    const pid = child.pid;
    let discoveredUrl = null;
    let discoveredHost = this.options.host || "127.0.0.1";
    let discoveredPort = this.options.port && this.options.port > 0 ? this.options.port : 0;
    let earlyExitError = null;
    const handleStdoutChunk = (chunk) => {
      const text = chunk.toString("utf-8");
      for (const line of text.split(/\r?\n/)) {
        this.pushLog(line);
        const markerIdx = line.indexOf("THREADS_BACKEND_READY ");
        if (markerIdx >= 0) {
          const jsonPart = line.slice(markerIdx + "THREADS_BACKEND_READY ".length).trim();
          try {
            const payload = JSON.parse(jsonPart);
            if (typeof payload.port === "number" && payload.port > 0) {
              discoveredPort = payload.port;
              discoveredHost = payload.host || discoveredHost;
              discoveredUrl = payload.url || `http://${discoveredHost}:${discoveredPort}`;
            }
          } catch {
          }
        }
      }
    };
    child.stdout?.on("data", handleStdoutChunk);
    child.stderr?.on("data", (chunk) => {
      for (const line of chunk.toString("utf-8").split(/\r?\n/)) {
        this.pushLog(`[stderr] ${line}`);
      }
    });
    child.once("exit", (code, signal) => {
      const wasExpected = this.stopping;
      this.child = null;
      this.runningInfo = null;
      if (!wasExpected) {
        const tail2 = this.recentLogs.slice(-10).join("\n");
        earlyExitError = new Error(
          `Backend server exited unexpectedly (code=${code}, signal=${signal}).${tail2 ? `
${tail2}` : ""}`
        );
      }
    });
    const deadline = Date.now() + startupTimeoutMs;
    while (Date.now() < deadline) {
      if (earlyExitError) {
        throw earlyExitError;
      }
      const candidateUrl = discoveredUrl || (discoveredPort > 0 ? `http://${discoveredHost}:${discoveredPort}` : null);
      if (candidateUrl) {
        const health = await probeHealthEndpoint(`${candidateUrl}/api/health`, 1e3);
        if (health.ok) {
          return {
            pid,
            host: health.host || discoveredHost,
            port: health.port || discoveredPort,
            url: candidateUrl,
            mode: spec.mode
          };
        }
      }
      await new Promise((r) => setTimeout(r, 80));
    }
    await this.stop();
    const tail = this.recentLogs.slice(-10).join("\n");
    throw new Error(
      `Timed out after ${startupTimeoutMs}ms waiting for Express backend /api/health.${tail ? `
${tail}` : ""}`
    );
  }
  async stop() {
    this.stopping = true;
    const child = this.child;
    if (!child) {
      this.runningInfo = null;
      return;
    }
    const pid = child.pid;
    const platform = this.options.platform ?? process.platform;
    if (child.exitCode !== null || child.killed) {
      this.child = null;
      this.runningInfo = null;
      return;
    }
    await new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        this.child = null;
        this.runningInfo = null;
        resolve();
      };
      child.once("exit", finish);
      try {
        child.kill("SIGTERM");
      } catch {
      }
      const forceTimer = setTimeout(async () => {
        if (settled) return;
        try {
          if (platform === "win32" && pid) {
            await execFileAsync("taskkill", ["/PID", String(pid), "/T", "/F"], {
              windowsHide: true,
              timeout: 4e3
            });
          } else {
            child.kill("SIGKILL");
          }
        } catch {
        } finally {
          setTimeout(finish, 100);
        }
      }, 1500);
      forceTimer.unref();
    });
  }
};

// electron/desktopStore.ts
var import_node_fs2 = __toESM(require("node:fs"), 1);
var import_node_path2 = __toESM(require("node:path"), 1);
var MEME_VIDEO_EXTENSIONS = ["mp4", "mov", "mkv", "m4v", "avi", "webm"];
var POP_AUDIO_EXTENSIONS = ["mp3", "wav", "m4a", "aac", "flac", "ogg"];
var IMAGE_EXTENSIONS = ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"];
function getDialogFiltersForKind(kind, platform = process.platform) {
  switch (kind) {
    case "memeVideo":
      return [
        { name: "Meme Video Files", extensions: MEME_VIDEO_EXTENSIONS },
        { name: "All Files", extensions: ["*"] }
      ];
    case "popAudio":
    case "voiceover":
      return [
        {
          name: kind === "popAudio" ? "Pop SFX Audio Files" : "Voiceover Audio Files",
          extensions: POP_AUDIO_EXTENSIONS
        },
        { name: "All Files", extensions: ["*"] }
      ];
    case "image":
      return [
        { name: "Threads Image Files", extensions: IMAGE_EXTENSIONS },
        { name: "All Files", extensions: ["*"] }
      ];
    case "executable":
      return platform === "win32" ? [
        { name: "Executable Files", extensions: ["exe", "bat", "cmd"] },
        { name: "All Files", extensions: ["*"] }
      ] : [{ name: "All Files", extensions: ["*"] }];
    case "media":
    default:
      return [
        {
          name: "Media Files",
          extensions: [...IMAGE_EXTENSIONS, ...MEME_VIDEO_EXTENSIONS, ...POP_AUDIO_EXTENSIONS]
        },
        { name: "All Files", extensions: ["*"] }
      ];
  }
}
var XML_SAVE_FILTERS = [
  { name: "Final Cut Pro 7 XML (XMEML)", extensions: ["xml"] }
];
var PREFERENCE_KEYS = [
  "recentThreadsFolder",
  "recentBackgroundFolder",
  "recentMusicLibraryFolder",
  "recentOutputFolder",
  "lastSelectedOutputXml",
  "lastSelectedPopAudio",
  "lastSelectedMemeVideo",
  "pythonPath",
  "ffmpegPath",
  "ffprobePath"
];
var URI_SCHEME_RE = /^[a-zA-Z][a-zA-Z0-9+.-]{1,}:/;
var WINDOWS_DRIVE_ABS_RE = /^[a-zA-Z]:[\\/]/;
var WINDOWS_INVALID_BODY_CHARS_RE = /[<>"|?*]/;
var WINDOWS_BLOCKED_PREFIXES_RE = /^([a-zA-Z]:)?[\\/](Windows|System Volume Information|\$Recycle\.Bin)([\\/]|$)/i;
var POSIX_BLOCKED_PREFIXES_RE = /^\/(etc|proc|sys|dev|boot|sbin|usr\/sbin)(\/|$)/;
function cleanPathString(rawInput, label) {
  const cleaned = String(rawInput ?? "").trim();
  if (!cleaned) {
    throw new Error(`${label} cannot be empty.`);
  }
  if (/[\0\x01-\x1f]/.test(cleaned)) {
    throw new Error(`${label} contains invalid control characters.`);
  }
  if (URI_SCHEME_RE.test(cleaned)) {
    throw new Error(`${label} must be a local filesystem path, not a URI: ${rawInput}`);
  }
  if (cleaned.startsWith("\\\\.\\") || cleaned.startsWith("\\\\?\\")) {
    throw new Error(`${label} cannot target Windows device namespaces: ${rawInput}`);
  }
  return cleaned;
}
function assertValidPlatformPath(cleaned, label, platform) {
  const pApi = platform === "win32" ? import_node_path2.default.win32 : import_node_path2.default.posix;
  if (platform === "win32") {
    if (!WINDOWS_DRIVE_ABS_RE.test(cleaned) && !cleaned.startsWith("\\\\")) {
      throw new Error(`${label} must be an absolute local path (e.g. C:\\, D:\\, E:\\): ${cleaned}`);
    }
    const body = WINDOWS_DRIVE_ABS_RE.test(cleaned) ? cleaned.slice(2) : cleaned;
    if (WINDOWS_INVALID_BODY_CHARS_RE.test(body)) {
      throw new Error(`${label} contains invalid Windows path characters: ${cleaned}`);
    }
    const resolved2 = pApi.resolve(cleaned);
    if (WINDOWS_BLOCKED_PREFIXES_RE.test(resolved2)) {
      throw new Error(`Access to protected Windows system directory is not allowed: ${cleaned}`);
    }
    return resolved2;
  }
  if (!pApi.isAbsolute(cleaned)) {
    throw new Error(`${label} must be an absolute path: ${cleaned}`);
  }
  if (WINDOWS_INVALID_BODY_CHARS_RE.test(cleaned)) {
    throw new Error(`${label} contains invalid filename characters: ${cleaned}`);
  }
  const resolved = pApi.resolve(cleaned);
  if (POSIX_BLOCKED_PREFIXES_RE.test(resolved)) {
    throw new Error(`Access to protected system path is not allowed: ${cleaned}`);
  }
  return resolved;
}
function validateExistingDirectory(rawPath, options = {}) {
  const platform = options.platform ?? process.platform;
  const cleaned = cleanPathString(rawPath, "Directory path");
  const resolved = assertValidPlatformPath(cleaned, "Directory path", platform);
  const existsFn = options.existsFn ?? import_node_fs2.default.existsSync;
  const statFn = options.statFn ?? import_node_fs2.default.statSync;
  if (!existsFn(resolved)) {
    throw new Error(`Folder does not exist: ${resolved}`);
  }
  const st = statFn(resolved);
  if (!st.isDirectory()) {
    throw new Error(`Selected path is not a folder: ${resolved}`);
  }
  return resolved;
}
function validateExistingFile(rawPath, options = {}) {
  const platform = options.platform ?? process.platform;
  const cleaned = cleanPathString(rawPath, "File path");
  const resolved = assertValidPlatformPath(cleaned, "File path", platform);
  const existsFn = options.existsFn ?? import_node_fs2.default.existsSync;
  const statFn = options.statFn ?? import_node_fs2.default.statSync;
  if (!existsFn(resolved)) {
    throw new Error(`File does not exist: ${resolved}`);
  }
  const st = statFn(resolved);
  if (!st.isFile()) {
    throw new Error(`Selected path is not a file: ${resolved}`);
  }
  return resolved;
}
function validateSaveXmlTarget(rawPath, platform = process.platform) {
  const cleaned = cleanPathString(rawPath, "XML output path");
  const withExt = /\.xml$/i.test(cleaned) ? cleaned : `${cleaned}.xml`;
  return assertValidPlatformPath(withExt, "XML output path", platform);
}
function writeXmlSafely(targetPath, xmlContent, platform = process.platform) {
  try {
    const validated = validateSaveXmlTarget(targetPath, platform);
    const parentDir = (platform === "win32" ? import_node_path2.default.win32 : import_node_path2.default.posix).dirname(validated);
    import_node_fs2.default.mkdirSync(parentDir, { recursive: true });
    import_node_fs2.default.writeFileSync(validated, xmlContent, "utf-8");
    return {
      canceled: false,
      filePath: validated,
      saved: true
    };
  } catch (err) {
    const msg = err instanceof Error ? err.message : "Failed to write XML output file.";
    return {
      canceled: false,
      filePath: targetPath,
      saved: false,
      error: msg
    };
  }
}
function loadDesktopPreferences(prefsFilePath) {
  try {
    if (!import_node_fs2.default.existsSync(prefsFilePath) || !import_node_fs2.default.statSync(prefsFilePath).isFile()) {
      return {};
    }
    const raw = JSON.parse(import_node_fs2.default.readFileSync(prefsFilePath, "utf-8"));
    const prefs = {};
    for (const key of PREFERENCE_KEYS) {
      const val = raw[key];
      if (typeof val === "string" && val.trim() && !/[\0\r\n]/.test(val)) {
        prefs[key] = val.trim();
      }
    }
    return prefs;
  } catch {
    return {};
  }
}
function saveDesktopPreferences(prefsFilePath, patch) {
  const current = loadDesktopPreferences(prefsFilePath);
  const merged = { ...current };
  for (const key of PREFERENCE_KEYS) {
    if (!(key in patch)) continue;
    const rawVal = patch[key];
    if (rawVal === void 0 || rawVal === null || String(rawVal).trim() === "") {
      delete merged[key];
      continue;
    }
    const cleaned = String(rawVal).trim();
    if (/[\0\r\n]/.test(cleaned)) {
      throw new Error(`Invalid control character in preference "${key}".`);
    }
    merged[key] = cleaned;
  }
  const dir = import_node_path2.default.dirname(prefsFilePath);
  import_node_fs2.default.mkdirSync(dir, { recursive: true });
  const tmpPath = `${prefsFilePath}.tmp-${process.pid}-${Date.now()}`;
  import_node_fs2.default.writeFileSync(tmpPath, JSON.stringify(merged, null, 2) + "\n", "utf-8");
  import_node_fs2.default.renameSync(tmpPath, prefsFilePath);
  return merged;
}
function preferenceKeyForDirectoryKind(kind) {
  switch (kind) {
    case "threads":
      return "recentThreadsFolder";
    case "background":
      return "recentBackgroundFolder";
    case "music":
      return "recentMusicLibraryFolder";
    case "output":
      return "recentOutputFolder";
    default:
      return null;
  }
}

// electron/security.ts
function buildDesktopCspHeader(backendOrigin, isDev2) {
  const originUrl = new URL(backendOrigin);
  const wsOrigin = `ws://${originUrl.host}`;
  const scriptSrc = isDev2 ? `script-src 'self' 'unsafe-inline' ${backendOrigin}` : `script-src 'self' ${backendOrigin}`;
  const connectSrc = isDev2 ? `connect-src 'self' ${backendOrigin} ${wsOrigin}` : `connect-src 'self' ${backendOrigin}`;
  return [
    `default-src 'self' ${backendOrigin}`,
    scriptSrc,
    `style-src 'self' 'unsafe-inline' ${backendOrigin}`,
    `img-src 'self' ${backendOrigin} data: blob:`,
    `media-src 'self' ${backendOrigin} blob:`,
    `font-src 'self' ${backendOrigin} data:`,
    connectSrc,
    `object-src 'none'`,
    `base-uri 'self'`,
    `frame-ancestors 'none'`
  ].join("; ");
}
function isAllowedAppUrl(targetUrl, allowedOrigin) {
  try {
    const parsedTarget = new URL(targetUrl);
    const parsedAllowed = new URL(allowedOrigin);
    if (parsedTarget.protocol !== "http:" && parsedTarget.protocol !== "https:") {
      return false;
    }
    return parsedTarget.origin === parsedAllowed.origin;
  } catch {
    return false;
  }
}

// electron/main.ts
var APP_TITLE = "Threads Timeline Builder";
var DEFAULT_XML_FILENAME = "Threads_Timeline_Generated.xml";
var isDev = process.env.THREADS_DESKTOP_DEV === "1" || !import_electron.app.isPackaged && process.env.NODE_ENV !== "production";
var appRoot = import_electron.app.isPackaged ? process.resourcesPath : import_node_path3.default.resolve(__dirname, "..");
var mainWindow = null;
var backendManager = null;
var backendUrl = "";
var backendPid = null;
var isQuitting = false;
var cspConfigured = false;
function getStoragePaths() {
  const userDataDir = import_electron.app.getPath("userData");
  return {
    userDataDir,
    preferencesPath: import_node_path3.default.join(userDataDir, "desktop-preferences.json"),
    runtimeConfigPath: import_node_path3.default.join(userDataDir, "runtime_config.json")
  };
}
function getAppIconPath() {
  const candidate = import_node_path3.default.join(appRoot, "electron", "assets", "icon.png");
  return import_node_fs3.default.existsSync(candidate) ? candidate : void 0;
}
function assertAuthorizedSender(senderFrameUrl) {
  if (!backendUrl || !senderFrameUrl || !isAllowedAppUrl(senderFrameUrl, backendUrl)) {
    throw new Error("Unauthorized IPC sender origin.");
  }
}
function configureCspHeader(origin) {
  if (cspConfigured) return;
  cspConfigured = true;
  const cspValue = buildDesktopCspHeader(origin, isDev);
  import_electron.session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    const responseHeaders = { ...details.responseHeaders || {} };
    if (isAllowedAppUrl(details.url, origin)) {
      responseHeaders["Content-Security-Policy"] = [cspValue];
    }
    callback({ responseHeaders });
  });
}
function registerIpcHandlers() {
  import_electron.ipcMain.handle("desktop:get-app-info", (event) => {
    assertAuthorizedSender(event.senderFrame?.url);
    const paths = getStoragePaths();
    return {
      isElectron: true,
      appName: APP_TITLE,
      appVersion: import_electron.app.getVersion(),
      platform: process.platform,
      userDataDir: paths.userDataDir,
      preferencesPath: paths.preferencesPath,
      runtimeConfigPath: paths.runtimeConfigPath,
      backendUrl,
      backendPid
    };
  });
  import_electron.ipcMain.handle(
    "desktop:get-preferences",
    (event) => {
      assertAuthorizedSender(event.senderFrame?.url);
      const { preferencesPath } = getStoragePaths();
      return loadDesktopPreferences(preferencesPath);
    }
  );
  import_electron.ipcMain.handle(
    "desktop:save-preferences",
    (event, patch) => {
      assertAuthorizedSender(event.senderFrame?.url);
      const { preferencesPath } = getStoragePaths();
      return saveDesktopPreferences(preferencesPath, patch || {});
    }
  );
  import_electron.ipcMain.handle(
    "desktop:select-directory",
    async (event, options = {}) => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const win = import_electron.BrowserWindow.fromWebContents(event.sender) ?? mainWindow;
        const { preferencesPath } = getStoragePaths();
        const prefs = loadDesktopPreferences(preferencesPath);
        const prefKey = preferenceKeyForDirectoryKind(options.kind);
        const preferredDefault = options.defaultPath && import_node_fs3.default.existsSync(options.defaultPath) ? options.defaultPath : prefKey && prefs[prefKey] && import_node_fs3.default.existsSync(prefs[prefKey]) ? prefs[prefKey] : void 0;
        const dialogOpts = {
          title: options.title || "Select Folder",
          defaultPath: preferredDefault,
          properties: ["openDirectory", "createDirectory"]
        };
        const result = win ? await import_electron.dialog.showOpenDialog(win, dialogOpts) : await import_electron.dialog.showOpenDialog(dialogOpts);
        if (result.canceled || result.filePaths.length === 0) {
          return { canceled: true, path: null };
        }
        const validated = validateExistingDirectory(result.filePaths[0]);
        if (prefKey) {
          saveDesktopPreferences(preferencesPath, { [prefKey]: validated });
        }
        return { canceled: false, path: validated };
      } catch (err) {
        return {
          canceled: false,
          path: null,
          error: err instanceof Error ? err.message : "Failed to select directory."
        };
      }
    }
  );
  import_electron.ipcMain.handle(
    "desktop:select-file",
    async (event, options) => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const win = import_electron.BrowserWindow.fromWebContents(event.sender) ?? mainWindow;
        const { preferencesPath } = getStoragePaths();
        const filters = getDialogFiltersForKind(options?.kind || "media");
        const defaultPath = options?.defaultPath && import_node_fs3.default.existsSync(options.defaultPath) ? options.defaultPath : void 0;
        const dialogOpts = {
          title: options?.title || "Select Media File",
          defaultPath,
          filters,
          properties: ["openFile"]
        };
        const result = win ? await import_electron.dialog.showOpenDialog(win, dialogOpts) : await import_electron.dialog.showOpenDialog(dialogOpts);
        if (result.canceled || result.filePaths.length === 0) {
          return { canceled: true, path: null };
        }
        const validated = validateExistingFile(result.filePaths[0]);
        if (options?.kind === "popAudio") {
          saveDesktopPreferences(preferencesPath, { lastSelectedPopAudio: validated });
        } else if (options?.kind === "memeVideo") {
          saveDesktopPreferences(preferencesPath, { lastSelectedMemeVideo: validated });
        }
        return { canceled: false, path: validated };
      } catch (err) {
        return {
          canceled: false,
          path: null,
          error: err instanceof Error ? err.message : "Failed to select file."
        };
      }
    }
  );
  import_electron.ipcMain.handle(
    "desktop:save-xml",
    async (event, options = {}) => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const win = import_electron.BrowserWindow.fromWebContents(event.sender) ?? mainWindow;
        const { preferencesPath } = getStoragePaths();
        const prefs = loadDesktopPreferences(preferencesPath);
        const defaultDir = prefs.recentOutputFolder && import_node_fs3.default.existsSync(prefs.recentOutputFolder) ? prefs.recentOutputFolder : import_electron.app.getPath("documents");
        const defaultTarget = options.defaultPath && options.defaultPath.trim() ? options.defaultPath.trim() : import_node_path3.default.join(defaultDir, DEFAULT_XML_FILENAME);
        const saveOpts = {
          title: "Choose XMEML v5 Output XML Path",
          defaultPath: defaultTarget,
          filters: XML_SAVE_FILTERS,
          properties: ["createDirectory", "showOverwriteConfirmation"]
        };
        const result = win ? await import_electron.dialog.showSaveDialog(win, saveOpts) : await import_electron.dialog.showSaveDialog(saveOpts);
        if (result.canceled || !result.filePath) {
          return { canceled: true, filePath: null, saved: false };
        }
        const targetPath = result.filePath;
        const outputDir = import_node_path3.default.dirname(targetPath);
        if (typeof options.xmlContent === "string" && options.xmlContent.trim().length > 0) {
          const writeRes = writeXmlSafely(targetPath, options.xmlContent);
          if (writeRes.saved && writeRes.filePath) {
            saveDesktopPreferences(preferencesPath, {
              recentOutputFolder: import_node_path3.default.dirname(writeRes.filePath),
              lastSelectedOutputXml: writeRes.filePath
            });
          }
          return writeRes;
        }
        saveDesktopPreferences(preferencesPath, {
          recentOutputFolder: outputDir,
          lastSelectedOutputXml: targetPath
        });
        return {
          canceled: false,
          filePath: targetPath,
          saved: false
        };
      } catch (err) {
        return {
          canceled: false,
          filePath: null,
          saved: false,
          error: err instanceof Error ? err.message : "Failed to open Save XML dialog."
        };
      }
    }
  );
  import_electron.ipcMain.handle(
    "desktop:open-folder",
    async (event, folderPath) => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const validated = validateExistingDirectory(folderPath);
        const openError = await import_electron.shell.openPath(validated);
        if (openError) {
          return { ok: false, error: openError };
        }
        return { ok: true, path: validated };
      } catch (err) {
        return {
          ok: false,
          error: err instanceof Error ? err.message : "Failed to open folder."
        };
      }
    }
  );
}
async function createMainWindow(url) {
  const win = new import_electron.BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1080,
    minHeight: 700,
    title: APP_TITLE,
    icon: getAppIconPath(),
    backgroundColor: "#09090b",
    autoHideMenuBar: true,
    webPreferences: {
      preload: import_node_path3.default.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false
    }
  });
  win.on("page-title-updated", (event) => {
    event.preventDefault();
    win.setTitle(APP_TITLE);
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAllowedAppUrl(targetUrl, url)) {
      event.preventDefault();
    }
  });
  await win.loadURL(url);
  return win;
}
async function shutdownBackendAndQuit() {
  if (isQuitting) return;
  isQuitting = true;
  try {
    await backendManager?.stop();
  } finally {
    import_electron.app.quit();
  }
}
var gotSingleInstanceLock = import_electron.app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  import_electron.app.quit();
} else {
  import_electron.app.setName(APP_TITLE);
  import_electron.app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
  import_electron.app.whenReady().then(async () => {
    try {
      const { userDataDir, runtimeConfigPath } = getStoragePaths();
      import_node_fs3.default.mkdirSync(userDataDir, { recursive: true });
      backendManager = new BackendManager({
        appRoot,
        userDataDir,
        runtimeConfigPath,
        isDev,
        host: "127.0.0.1",
        port: 0
      });
      const info = await backendManager.start();
      backendUrl = info.url;
      backendPid = info.pid;
      configureCspHeader(backendUrl);
      registerIpcHandlers();
      mainWindow = await createMainWindow(backendUrl);
      mainWindow.on("closed", () => {
        mainWindow = null;
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      import_electron.dialog.showErrorBox(`${APP_TITLE} \u2014 Startup Error`, msg);
      await shutdownBackendAndQuit();
    }
  });
  import_electron.app.on("before-quit", (event) => {
    if (!isQuitting && backendManager?.isRunning()) {
      event.preventDefault();
      void shutdownBackendAndQuit();
    }
  });
  import_electron.app.on("window-all-closed", () => {
    if (process.platform !== "darwin") {
      void shutdownBackendAndQuit();
    }
  });
}
