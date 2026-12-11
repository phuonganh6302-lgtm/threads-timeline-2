import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {BackendManager, resolveBackendLaunchSpec} from './electron/backendManager.ts';
import {
  getDialogFiltersForKind,
  loadDesktopPreferences,
  saveDesktopPreferences,
  validateExistingDirectory,
  validateExistingFile,
  validateSaveXmlTarget,
  writeXmlSafely,
} from './electron/desktopStore.ts';
import {buildDesktopCspHeader, isAllowedAppUrl} from './electron/security.ts';
import {createApp} from './server.ts';

function httpGet(url: string): Promise<{status: number; headers: http.IncomingHttpHeaders; body: string}> {
  return new Promise((resolve, reject) => {
    http
      .get(url, (res) => {
        let body = '';
        res.setEncoding('utf-8');
        res.on('data', (c) => {
          body += c;
        });
        res.on('end', () => {
          resolve({status: res.statusCode ?? 0, headers: res.headers, body});
        });
      })
      .on('error', reject);
  });
}

test('Express backend binds strictly to 127.0.0.1 by default with no wildcard CORS and clean close', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ttb-server-bind-'));
  const distDir = path.join(process.cwd(), 'dist');
  const hadDist = fs.existsSync(distDir);
  if (!hadDist) {
    fs.mkdirSync(distDir, {recursive: true});
    fs.writeFileSync(path.join(distDir, 'index.html'), '<!doctype html><html></html>', 'utf-8');
  }

  const instance = await createApp({
    port: 0,
    nodeEnv: 'production',
    runtimeConfigPath: path.join(tmpDir, 'runtime_config.json'),
  });

  try {
    const addr = instance.server.address();
    assert.ok(addr && typeof addr === 'object');
    assert.equal(addr.address, '127.0.0.1');
    assert.ok(addr.port > 0);
    assert.equal(instance.host, '127.0.0.1');
    assert.equal(instance.port, addr.port);

    const health = await httpGet(`${instance.url}/api/health`);
    assert.equal(health.status, 200);
    assert.equal(health.headers['access-control-allow-origin'], undefined);
    const parsed = JSON.parse(health.body) as {ok: boolean; host: string; port: number};
    assert.equal(parsed.ok, true);
    assert.equal(parsed.host, '127.0.0.1');
    assert.equal(parsed.port, addr.port);
  } finally {
    await instance.close();
    fs.rmSync(tmpDir, {recursive: true, force: true});
    if (!hadDist) {
      fs.rmSync(distDir, {recursive: true, force: true});
    }
  }
});

test('BackendManager launch spec isolates dev vs packaged mode and manages single-instance lifecycle cleanly', async () => {
  const rootDir = process.cwd();
  const builtServer = path.join(rootDir, 'dist-server', 'server.mjs');
  assert.ok(
    fs.existsSync(builtServer),
    'dist-server/server.mjs must exist (run npm run build before test:desktop)'
  );

  const tmpUserData = fs.mkdtempSync(path.join(os.tmpdir(), 'ttb-userdata-'));
  const runtimeCfg = path.join(tmpUserData, 'runtime_config.json');

  try {
    const devSpec = resolveBackendLaunchSpec({
      appRoot: rootDir,
      userDataDir: tmpUserData,
      runtimeConfigPath: runtimeCfg,
      isDev: true,
    });
    assert.equal(devSpec.mode, 'dev');
    assert.ok(devSpec.args.some((a) => a.endsWith('server.ts')));
    assert.equal(devSpec.env.HOST, '127.0.0.1');
    assert.equal(devSpec.env.THREADS_RUNTIME_CONFIG_PATH, runtimeCfg);
    assert.equal(devSpec.env.ELECTRON_RUN_AS_NODE, '1');

    const prodSpec = resolveBackendLaunchSpec({
      appRoot: rootDir,
      userDataDir: tmpUserData,
      runtimeConfigPath: runtimeCfg,
      isDev: false,
    });
    assert.equal(prodSpec.mode, 'packaged');
    assert.deepEqual(prodSpec.args, [builtServer]);
    assert.equal(prodSpec.args.some((a) => a.includes('tsx')), false);
    assert.equal(prodSpec.env.NODE_ENV, 'production');

    const manager = new BackendManager({
      appRoot: rootDir,
      userDataDir: tmpUserData,
      runtimeConfigPath: runtimeCfg,
      isDev: false,
      host: '127.0.0.1',
      port: 0,
      nodeExecPath: process.execPath,
      useElectronAsNode: false,
      startupTimeoutMs: 15_000,
    });

    const firstStart = await manager.start();
    assert.equal(firstStart.host, '127.0.0.1');
    assert.ok(firstStart.port > 0);
    assert.ok(firstStart.pid > 0);
    assert.equal(manager.isRunning(), true);

    // Single-instance guard: calling start() again returns the exact same backend process
    const secondStart = await manager.start();
    assert.equal(secondStart.pid, firstStart.pid);
    assert.equal(secondStart.port, firstStart.port);

    const health = await httpGet(`${firstStart.url}/api/health`);
    assert.equal(health.status, 200);
    assert.equal(JSON.parse(health.body).pid, firstStart.pid);

    await manager.stop();
    assert.equal(manager.isRunning(), false);

    // Ensure process terminated cleanly (no zombie backend process left behind)
    let stillAlive = false;
    try {
      process.kill(firstStart.pid, 0);
      stillAlive = true;
    } catch {
      stillAlive = false;
    }
    assert.equal(stillAlive, false);
  } finally {
    fs.rmSync(tmpUserData, {recursive: true, force: true});
  }
});

test('Desktop preferences persist in userData with Windows drives, spaces, Vietnamese Unicode, &, #, and parentheses', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ttb-prefs-'));
  try {
    const prefsPath = path.join(tmpDir, 'userData', 'desktop-preferences.json');
    assert.deepEqual(loadDesktopPreferences(prefsPath), {});

    const saved1 = saveDesktopPreferences(prefsPath, {
      recentThreadsFolder: 'D:\\Threads Projects (2026)\\Chủ đề #1 & 2\\Bài mới',
      recentBackgroundFolder: 'E:\\Gameplay & Loop (60fps)\\Minecraft #1',
      recentMusicLibraryFolder: 'C:\\Users\\Minh Anh\\Music Library & SFX (v2)',
    });
    assert.equal(saved1.recentThreadsFolder, 'D:\\Threads Projects (2026)\\Chủ đề #1 & 2\\Bài mới');
    assert.equal(saved1.recentBackgroundFolder, 'E:\\Gameplay & Loop (60fps)\\Minecraft #1');

    // Partial update merges without wiping earlier keys
    const saved2 = saveDesktopPreferences(prefsPath, {
      recentOutputFolder: 'D:\\Exports & XML (Final)\\Tuần #04',
      lastSelectedOutputXml: 'D:\\Exports & XML (Final)\\Tuần #04\\Threads_Timeline_Generated.xml',
    });
    assert.equal(saved2.recentThreadsFolder, saved1.recentThreadsFolder);
    assert.equal(saved2.recentOutputFolder, 'D:\\Exports & XML (Final)\\Tuần #04');

    const reloaded = loadDesktopPreferences(prefsPath);
    assert.deepEqual(reloaded, saved2);
  } finally {
    fs.rmSync(tmpDir, {recursive: true, force: true});
  }
});

test('Dialog filters, directory/file validators, and safe XML writer handle special paths and invalid targets', () => {
  const memeFilters = getDialogFiltersForKind('memeVideo', 'win32');
  assert.ok(memeFilters[0].extensions.includes('mp4'));
  assert.ok(memeFilters[0].extensions.includes('mov'));
  assert.ok(memeFilters[0].extensions.includes('webm'));

  const popFilters = getDialogFiltersForKind('popAudio', 'win32');
  assert.ok(popFilters[0].extensions.includes('wav'));
  assert.ok(popFilters[0].extensions.includes('mp3'));

  const imageFilters = getDialogFiltersForKind('image', 'win32');
  assert.ok(imageFilters[0].extensions.includes('png'));
  assert.ok(imageFilters[0].extensions.includes('webp'));

  const voFilters = getDialogFiltersForKind('voiceover', 'win32');
  assert.ok(voFilters[0].extensions.includes('mp3'));
  assert.ok(voFilters[0].extensions.includes('wav'));

  // Missing dir & file errors
  assert.throws(
    () => validateExistingDirectory(path.join(os.tmpdir(), 'definitely-missing-folder-xyz-35d2')),
    /Folder does not exist/
  );
  assert.throws(
    () => validateExistingDirectory('C:\\Windows\\System32', {platform: 'win32', existsFn: () => true, statFn: () => ({isDirectory: () => true})}),
    /protected Windows system directory/
  );
  assert.throws(
    () => validateSaveXmlTarget('D:\\Exports\\bad|name?.xml', 'win32'),
    /invalid Windows path characters/
  );
  assert.equal(
    validateSaveXmlTarget('D:\\Exports & #1\\MyTimeline (5)', 'win32'),
    'D:\\Exports & #1\\MyTimeline (5).xml'
  );

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ttb-dialog-'));
  try {
    const specialDir = path.join(tmpDir, 'Thư mục (5) & #1');
    fs.mkdirSync(specialDir, {recursive: true});
    const mediaFile = path.join(specialDir, 'Hollow Pop (01) & #2.wav');
    fs.writeFileSync(mediaFile, 'RIFFstub');

    assert.equal(validateExistingDirectory(specialDir), specialDir);
    assert.equal(validateExistingFile(mediaFile), mediaFile);
    assert.throws(() => validateExistingDirectory(mediaFile), /not a folder/);
    assert.throws(() => validateExistingFile(specialDir), /not a file/);

    const nestedOut = path.join(tmpDir, 'New Output & #2 (Final)', 'Threads_Timeline_Generated');
    const writeRes = writeXmlSafely(nestedOut, '<?xml version="1.0"?><xmeml version="5"></xmeml>');
    assert.equal(writeRes.saved, true);
    assert.ok(writeRes.filePath?.endsWith('.xml'));
    assert.equal(
      fs.readFileSync(writeRes.filePath!, 'utf-8'),
      '<?xml version="1.0"?><xmeml version="5"></xmeml>'
    );
  } finally {
    fs.rmSync(tmpDir, {recursive: true, force: true});
  }
});

test('Electron security policy enforces strict CSP, localhost origin allowlist, and secure BrowserWindow/preload flags', () => {
  const origin = 'http://127.0.0.1:45123';
  const prodCsp = buildDesktopCspHeader(origin, false);
  assert.match(prodCsp, /default-src 'self' http:\/\/127\.0\.0\.1:45123/);
  assert.match(prodCsp, /script-src 'self' http:\/\/127\.0\.0\.1:45123/);
  assert.doesNotMatch(prodCsp, /script-src[^;]*'unsafe-inline'/);
  assert.doesNotMatch(prodCsp, /script-src[^;]*'unsafe-eval'/);
  assert.doesNotMatch(prodCsp, /ws:/);

  const devCsp = buildDesktopCspHeader(origin, true);
  assert.match(devCsp, /ws:\/\/127\.0\.0\.1:45123/);

  assert.equal(isAllowedAppUrl('http://127.0.0.1:45123/', origin), true);
  assert.equal(isAllowedAppUrl('http://127.0.0.1:45123/api/state', origin), true);
  assert.equal(isAllowedAppUrl('https://evil.example.com/', origin), false);
  assert.equal(isAllowedAppUrl('http://127.0.0.1:9999/', origin), false);
  assert.equal(isAllowedAppUrl('file:///C:/Windows/win.ini', origin), false);
  assert.equal(isAllowedAppUrl('javascript:alert(1)', origin), false);

  const mainSource = fs.readFileSync(path.join(process.cwd(), 'electron', 'main.ts'), 'utf-8');
  assert.match(mainSource, /contextIsolation:\s*true/);
  assert.match(mainSource, /nodeIntegration:\s*false/);
  assert.match(mainSource, /sandbox:\s*true/);
  assert.match(mainSource, /webSecurity:\s*true/);
  assert.match(mainSource, /allowRunningInsecureContent:\s*false/);
  assert.match(mainSource, /requestSingleInstanceLock\(\)/);
  assert.match(mainSource, /setWindowOpenHandler/);

  const preloadSource = fs.readFileSync(path.join(process.cwd(), 'electron', 'preload.ts'), 'utf-8');
  assert.match(preloadSource, /contextBridge\.exposeInMainWorld\('desktopBridge'/);
  assert.doesNotMatch(preloadSource, /node:fs|child_process|enableRemoteModule/);
});
