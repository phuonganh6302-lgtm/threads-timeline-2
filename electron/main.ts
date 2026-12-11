import {app, BrowserWindow, dialog, ipcMain, session, shell} from 'electron';
import fs from 'node:fs';
import path from 'node:path';
import {BackendManager} from './backendManager.ts';
import {
  getDialogFiltersForKind,
  loadDesktopPreferences,
  preferenceKeyForDirectoryKind,
  saveDesktopPreferences,
  validateExistingDirectory,
  validateExistingFile,
  writeXmlSafely,
  XML_SAVE_FILTERS,
} from './desktopStore.ts';
import type {
  DesktopAppInfo,
  DesktopPreferences,
  DialogPathResult,
  DirectoryKind,
  MediaFileKind,
  OpenFolderResult,
  SaveXmlOptions,
  SaveXmlResult,
} from './desktopTypes.ts';
import {buildDesktopCspHeader, isAllowedAppUrl} from './security.ts';

const APP_TITLE = 'Threads Timeline Builder';
const DEFAULT_XML_FILENAME = 'Threads_Timeline_Generated.xml';

const isDev =
  process.env.THREADS_DESKTOP_DEV === '1' ||
  (!app.isPackaged && process.env.NODE_ENV !== 'production');

const appRoot = app.isPackaged
  ? process.resourcesPath
  : path.resolve(__dirname, '..');

let mainWindow: BrowserWindow | null = null;
let backendManager: BackendManager | null = null;
let backendUrl = '';
let backendPid: number | null = null;
let isQuitting = false;
let cspConfigured = false;

function getStoragePaths() {
  const userDataDir = app.getPath('userData');
  return {
    userDataDir,
    preferencesPath: path.join(userDataDir, 'desktop-preferences.json'),
    runtimeConfigPath: path.join(userDataDir, 'runtime_config.json'),
  };
}

function getAppIconPath(): string | undefined {
  const candidate = path.join(appRoot, 'electron', 'assets', 'icon.png');
  return fs.existsSync(candidate) ? candidate : undefined;
}

function assertAuthorizedSender(senderFrameUrl: string | undefined): void {
  if (!backendUrl || !senderFrameUrl || !isAllowedAppUrl(senderFrameUrl, backendUrl)) {
    throw new Error('Unauthorized IPC sender origin.');
  }
}

function configureCspHeader(origin: string): void {
  if (cspConfigured) return;
  cspConfigured = true;
  const cspValue = buildDesktopCspHeader(origin, isDev);
  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    const responseHeaders = {...(details.responseHeaders || {})};
    if (isAllowedAppUrl(details.url, origin)) {
      responseHeaders['Content-Security-Policy'] = [cspValue];
    }
    callback({responseHeaders});
  });
}

function registerIpcHandlers(): void {
  ipcMain.handle('desktop:get-app-info', (event): DesktopAppInfo => {
    assertAuthorizedSender(event.senderFrame?.url);
    const paths = getStoragePaths();
    return {
      isElectron: true,
      appName: APP_TITLE,
      appVersion: app.getVersion(),
      platform: process.platform,
      userDataDir: paths.userDataDir,
      preferencesPath: paths.preferencesPath,
      runtimeConfigPath: paths.runtimeConfigPath,
      backendUrl,
      backendPid,
    };
  });

  ipcMain.handle(
    'desktop:get-preferences',
    (event): DesktopPreferences => {
      assertAuthorizedSender(event.senderFrame?.url);
      const {preferencesPath} = getStoragePaths();
      return loadDesktopPreferences(preferencesPath);
    }
  );

  ipcMain.handle(
    'desktop:save-preferences',
    (event, patch: Partial<DesktopPreferences>): DesktopPreferences => {
      assertAuthorizedSender(event.senderFrame?.url);
      const {preferencesPath} = getStoragePaths();
      return saveDesktopPreferences(preferencesPath, patch || {});
    }
  );

  ipcMain.handle(
    'desktop:select-directory',
    async (
      event,
      options: {title?: string; defaultPath?: string; kind?: DirectoryKind} = {}
    ): Promise<DialogPathResult> => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const win = BrowserWindow.fromWebContents(event.sender) ?? mainWindow;
        const {preferencesPath} = getStoragePaths();
        const prefs = loadDesktopPreferences(preferencesPath);
        const prefKey = preferenceKeyForDirectoryKind(options.kind);

        const preferredDefault =
          options.defaultPath && fs.existsSync(options.defaultPath)
            ? options.defaultPath
            : prefKey && prefs[prefKey] && fs.existsSync(prefs[prefKey]!)
            ? prefs[prefKey]
            : undefined;

        const dialogOpts: Electron.OpenDialogOptions = {
          title: options.title || 'Select Folder',
          defaultPath: preferredDefault,
          properties: ['openDirectory', 'createDirectory'],
        };

        const result = win
          ? await dialog.showOpenDialog(win, dialogOpts)
          : await dialog.showOpenDialog(dialogOpts);

        if (result.canceled || result.filePaths.length === 0) {
          return {canceled: true, path: null};
        }

        const validated = validateExistingDirectory(result.filePaths[0]);
        if (prefKey) {
          saveDesktopPreferences(preferencesPath, {[prefKey]: validated});
        }
        return {canceled: false, path: validated};
      } catch (err: unknown) {
        return {
          canceled: false,
          path: null,
          error: err instanceof Error ? err.message : 'Failed to select directory.',
        };
      }
    }
  );

  ipcMain.handle(
    'desktop:select-file',
    async (
      event,
      options: {kind: MediaFileKind; title?: string; defaultPath?: string}
    ): Promise<DialogPathResult> => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const win = BrowserWindow.fromWebContents(event.sender) ?? mainWindow;
        const {preferencesPath} = getStoragePaths();
        const filters = getDialogFiltersForKind(options?.kind || 'media');

        const defaultPath =
          options?.defaultPath && fs.existsSync(options.defaultPath)
            ? options.defaultPath
            : undefined;

        const dialogOpts: Electron.OpenDialogOptions = {
          title: options?.title || 'Select Media File',
          defaultPath,
          filters,
          properties: ['openFile'],
        };

        const result = win
          ? await dialog.showOpenDialog(win, dialogOpts)
          : await dialog.showOpenDialog(dialogOpts);

        if (result.canceled || result.filePaths.length === 0) {
          return {canceled: true, path: null};
        }

        const validated = validateExistingFile(result.filePaths[0]);
        if (options?.kind === 'popAudio') {
          saveDesktopPreferences(preferencesPath, {lastSelectedPopAudio: validated});
        } else if (options?.kind === 'memeVideo') {
          saveDesktopPreferences(preferencesPath, {lastSelectedMemeVideo: validated});
        }
        return {canceled: false, path: validated};
      } catch (err: unknown) {
        return {
          canceled: false,
          path: null,
          error: err instanceof Error ? err.message : 'Failed to select file.',
        };
      }
    }
  );

  ipcMain.handle(
    'desktop:save-xml',
    async (event, options: SaveXmlOptions = {}): Promise<SaveXmlResult> => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const win = BrowserWindow.fromWebContents(event.sender) ?? mainWindow;
        const {preferencesPath} = getStoragePaths();
        const prefs = loadDesktopPreferences(preferencesPath);

        const defaultDir =
          prefs.recentOutputFolder && fs.existsSync(prefs.recentOutputFolder)
            ? prefs.recentOutputFolder
            : app.getPath('documents');

        const defaultTarget =
          options.defaultPath && options.defaultPath.trim()
            ? options.defaultPath.trim()
            : path.join(defaultDir, DEFAULT_XML_FILENAME);

        const saveOpts: Electron.SaveDialogOptions = {
          title: 'Choose XMEML v5 Output XML Path',
          defaultPath: defaultTarget,
          filters: XML_SAVE_FILTERS,
          properties: ['createDirectory', 'showOverwriteConfirmation'],
        };

        const result = win
          ? await dialog.showSaveDialog(win, saveOpts)
          : await dialog.showSaveDialog(saveOpts);

        if (result.canceled || !result.filePath) {
          return {canceled: true, filePath: null, saved: false};
        }

        const targetPath = result.filePath;
        const outputDir = path.dirname(targetPath);

        if (typeof options.xmlContent === 'string' && options.xmlContent.trim().length > 0) {
          const writeRes = writeXmlSafely(targetPath, options.xmlContent);
          if (writeRes.saved && writeRes.filePath) {
            saveDesktopPreferences(preferencesPath, {
              recentOutputFolder: path.dirname(writeRes.filePath),
              lastSelectedOutputXml: writeRes.filePath,
            });
          }
          return writeRes;
        }

        saveDesktopPreferences(preferencesPath, {
          recentOutputFolder: outputDir,
          lastSelectedOutputXml: targetPath,
        });
        return {
          canceled: false,
          filePath: targetPath,
          saved: false,
        };
      } catch (err: unknown) {
        return {
          canceled: false,
          filePath: null,
          saved: false,
          error: err instanceof Error ? err.message : 'Failed to open Save XML dialog.',
        };
      }
    }
  );

  ipcMain.handle(
    'desktop:open-folder',
    async (event, folderPath: string): Promise<OpenFolderResult> => {
      assertAuthorizedSender(event.senderFrame?.url);
      try {
        const validated = validateExistingDirectory(folderPath);
        const openError = await shell.openPath(validated);
        if (openError) {
          return {ok: false, error: openError};
        }
        return {ok: true, path: validated};
      } catch (err: unknown) {
        return {
          ok: false,
          error: err instanceof Error ? err.message : 'Failed to open folder.',
        };
      }
    }
  );
}

async function createMainWindow(url: string): Promise<BrowserWindow> {
  const win = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1080,
    minHeight: 700,
    title: APP_TITLE,
    icon: getAppIconPath(),
    backgroundColor: '#09090b',
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
    },
  });

  win.on('page-title-updated', (event) => {
    event.preventDefault();
    win.setTitle(APP_TITLE);
  });

  win.webContents.setWindowOpenHandler(() => ({action: 'deny'}));

  win.webContents.on('will-navigate', (event, targetUrl) => {
    if (!isAllowedAppUrl(targetUrl, url)) {
      event.preventDefault();
    }
  });

  await win.loadURL(url);
  return win;
}

async function shutdownBackendAndQuit(): Promise<void> {
  if (isQuitting) return;
  isQuitting = true;
  try {
    await backendManager?.stop();
  } finally {
    app.quit();
  }
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.setName(APP_TITLE);

  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    try {
      const {userDataDir, runtimeConfigPath} = getStoragePaths();
      fs.mkdirSync(userDataDir, {recursive: true});

      backendManager = new BackendManager({
        appRoot,
        userDataDir,
        runtimeConfigPath,
        isDev,
        host: '127.0.0.1',
        port: 0,
      });

      const info = await backendManager.start();
      backendUrl = info.url;
      backendPid = info.pid;

      configureCspHeader(backendUrl);
      registerIpcHandlers();
      mainWindow = await createMainWindow(backendUrl);
      mainWindow.on('closed', () => {
        mainWindow = null;
      });
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      dialog.showErrorBox(`${APP_TITLE} — Startup Error`, msg);
      await shutdownBackendAndQuit();
    }
  });

  app.on('before-quit', (event) => {
    if (!isQuitting && backendManager?.isRunning()) {
      event.preventDefault();
      void shutdownBackendAndQuit();
    }
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') {
      void shutdownBackendAndQuit();
    }
  });
}
