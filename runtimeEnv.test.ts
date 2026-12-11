import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {
  buildChildProcessEnv,
  detectFfmpegTools,
  inspectRuntimeEnvironment,
  loadRuntimePathsConfig,
  resolveLocalUserPath,
  resolvePythonRuntime,
  saveRuntimePathsConfig,
} from './runtimeEnv.ts';
import type {ExecRunner} from './runtimeEnv.ts';

test('Python resolver follows Windows priority order: configured -> py -3 -> python -> fallbacks', async () => {
  const calls: Array<{file: string; args: string[]}> = [];
  const mockExec: ExecRunner = async (file, args) => {
    calls.push({file, args});
    if (file === 'py' && args[0] === '-3') {
      return {
        stdout: JSON.stringify({
          executable: 'C:\\Program Files\\Python312\\python.exe',
          major: 3,
          minor: 12,
          micro: 4,
          version: '3.12.4',
        }),
        stderr: '',
      };
    }
    throw new Error('not found');
  };

  const res = await resolvePythonRuntime({
    platform: 'win32',
    env: {},
    execRunner: mockExec,
    fileExists: () => false,
  });

  assert.equal(res.ok, true);
  assert.equal(res.command, 'py');
  assert.deepEqual(res.prefixArgs, ['-3']);
  assert.equal(res.version, '3.12.4');
  assert.equal(res.source, 'py_launcher');
  assert.equal(calls[0].file, 'py');
  assert.deepEqual(calls[0].args.slice(0, 2), ['-3', '-c']);
});

test('Python resolver prefers valid user-configured executable with spaces, Unicode, and parentheses', async () => {
  const configured = 'C:\\Users\\Minh Anh\\Đồ án (5) & Test\\venv\\Scripts\\python.exe';
  const calls: Array<{file: string; args: string[]}> = [];
  const mockExec: ExecRunner = async (file, args) => {
    calls.push({file, args});
    assert.equal(file, configured);
    assert.equal(args[0], '-c');
    return {
      stdout: JSON.stringify({
        executable: configured,
        major: 3,
        minor: 11,
        micro: 9,
        version: '3.11.9',
      }),
      stderr: '',
    };
  };

  const res = await resolvePythonRuntime({
    platform: 'win32',
    configuredPythonPath: configured,
    env: {},
    execRunner: mockExec,
    fileExists: () => false,
  });

  assert.equal(res.ok, true);
  assert.equal(res.source, 'configured');
  assert.equal(res.command, configured);
  assert.equal(res.executablePath, configured);
  assert.equal(calls.length, 1);
});

test('Python resolver detects Windows Microsoft Store alias and falls back to working Python >= 3.10', async () => {
  const mockExec: ExecRunner = async (file, args) => {
    if (file === 'py' && args[0] === '-3') {
      throw new Error('ENOENT py');
    }
    if (file === 'python') {
      return {
        stdout: '',
        stderr:
          'Python was not found; run without arguments to install from the Microsoft Store, or disable this shortcut from Settings > Manage App Execution Aliases.',
      };
    }
    if (file === 'python3') {
      return {
        stdout: JSON.stringify({
          executable: 'C:\\Python39\\python.exe',
          major: 3,
          minor: 9,
          micro: 18,
          version: '3.9.18',
        }),
        stderr: '',
      };
    }
    if (file === 'C:\\Python312\\python.exe') {
      return {
        stdout: JSON.stringify({
          executable: 'C:\\Python312\\python.exe',
          major: 3,
          minor: 12,
          micro: 1,
          version: '3.12.1',
        }),
        stderr: '',
      };
    }
    throw new Error('not found');
  };

  const res = await resolvePythonRuntime({
    platform: 'win32',
    env: {},
    execRunner: mockExec,
    fileExists: (p) => p === 'C:\\Python312\\python.exe',
  });

  assert.equal(res.ok, true);
  assert.equal(res.windowsStoreAliasDetected, true);
  assert.equal(res.command, 'C:\\Python312\\python.exe');
  assert.equal(res.version, '3.12.1');
  assert.ok(res.attempts.some((a) => a.command === 'python' && a.isWindowsStoreAlias));
  assert.ok(res.attempts.some((a) => a.command === 'python3' && (a.reason || '').includes('3.10+')));
});

test('Python resolver fails closed with clear Windows Store instructions when no real Python exists', async () => {
  const mockExec: ExecRunner = async (file) => {
    if (file === 'python' || file === 'python3') {
      const err = new Error('Python was not found; run without arguments to install from the Microsoft Store.') as Error & {
        code?: number;
      };
      err.code = 9009;
      throw err;
    }
    throw new Error('not found');
  };

  const res = await resolvePythonRuntime({
    platform: 'win32',
    env: {},
    execRunner: mockExec,
    fileExists: () => false,
  });

  assert.equal(res.ok, false);
  assert.equal(res.windowsStoreAliasDetected, true);
  assert.match(res.error || '', /Python 3\.10\+/);
  assert.match(res.error || '', /App execution aliases/i);
  assert.ok((res.installInstructions || []).length >= 3);
});

test('FFmpeg and FFprobe detector finds configured binary, auto-discovers sibling ffprobe, and builds child PATH', async () => {
  const ffmpegExe = 'D:\\Tools & Apps\\ffmpeg (build)\\bin\\ffmpeg.exe';
  const ffprobeExe = 'D:\\Tools & Apps\\ffmpeg (build)\\bin\\ffprobe.exe';

  const mockExec: ExecRunner = async (file, args) => {
    assert.deepEqual(args, ['-version']);
    if (file === ffmpegExe) {
      return {stdout: 'ffmpeg version 7.0.2-essentials_build Copyright (c) 2000-2024', stderr: ''};
    }
    if (file === ffprobeExe) {
      return {stdout: 'ffprobe version 7.0.2-essentials_build Copyright (c) 2000-2024', stderr: ''};
    }
    throw new Error('ENOENT');
  };

  const tools = await detectFfmpegTools({
    platform: 'win32',
    configuredFfmpegPath: ffmpegExe,
    env: {},
    execRunner: mockExec,
    fileExists: (p) => p === ffmpegExe || p === ffprobeExe,
  });

  assert.equal(tools.ok, true);
  assert.equal(tools.ffmpeg.ok, true);
  assert.equal(tools.ffmpeg.source, 'configured');
  assert.equal(tools.ffmpeg.version, '7.0.2-essentials_build');
  assert.equal(tools.ffprobe.ok, true);
  assert.equal(tools.ffprobe.source, 'sibling');
  assert.equal(tools.ffprobe.executablePath, ffprobeExe);

  const childEnv = buildChildProcessEnv({Path: 'C:\\Windows\\System32'}, tools, 'win32');
  assert.equal(
    childEnv.Path,
    'D:\\Tools & Apps\\ffmpeg (build)\\bin;C:\\Windows\\System32'
  );
});

test('FFmpeg detector reports actionable failure when missing', async () => {
  const tools = await detectFfmpegTools({
    platform: 'win32',
    env: {},
    execRunner: async () => {
      throw new Error('ENOENT');
    },
    fileExists: () => false,
  });

  assert.equal(tools.ok, false);
  assert.equal(tools.ffmpeg.ok, false);
  assert.equal(tools.ffprobe.ok, false);
  assert.match(tools.error || '', /ffmpeg executable was not found/i);
  assert.match(tools.error || '', /ffprobe executable was not found/i);
});

test('Windows path validation supports C/D/E drives, spaces, Vietnamese Unicode, &, #, and parentheses while blocking unsafe paths', () => {
  const winOpts = {
    rootDir: 'C:\\Users\\AD\\Downloads\\thread-timeline (5)',
    platform: 'win32' as const,
    mustExist: true,
    existsFn: () => true,
    statFn: (target: string) => ({
      isFile: () => /\.[a-z0-9]+$/i.test(target),
      isDirectory: () => !/\.[a-z0-9]+$/i.test(target),
    }),
  };

  // Valid C:, D:, E: drive paths with spaces, Unicode, &, #, and parentheses
  const cFile = resolveLocalUserPath(
    'C:\\Users\\AD\\Downloads\\thread-timeline (5)\\test_assets\\ảnh #1 & test.png',
    'file',
    winOpts
  );
  assert.equal(
    cFile,
    'C:\\Users\\AD\\Downloads\\thread-timeline (5)\\test_assets\\ảnh #1 & test.png'
  );

  const dDir = resolveLocalUserPath(
    'D:\\Threads Projects (2026)\\Chủ đề #1 & 2\\Music_Library',
    'dir',
    winOpts
  );
  assert.equal(dDir, 'D:\\Threads Projects (2026)\\Chủ đề #1 & 2\\Music_Library');

  const eFile = resolveLocalUserPath(
    'E:\\Memes & SFX\\Pop (Hollow) #01.wav',
    'file',
    winOpts
  );
  assert.equal(eFile, 'E:\\Memes & SFX\\Pop (Hollow) #01.wav');

  // Relative path inside workspace works cleanly
  const relFile = resolveLocalUserPath('test_assets\\vo_01.mp3', 'file', winOpts);
  assert.equal(relFile, 'C:\\Users\\AD\\Downloads\\thread-timeline (5)\\test_assets\\vo_01.mp3');

  // Relative traversal outside workspace is blocked
  assert.throws(
    () => resolveLocalUserPath('..\\..\\secret.txt', 'file', winOpts),
    /cannot escape project workspace/
  );

  // URI schemes, device namespaces, illegal Windows chars, and Windows system dirs are blocked
  assert.throws(() => resolveLocalUserPath('file:///C:/test.png', 'file', winOpts), /not a URI/);
  assert.throws(() => resolveLocalUserPath('http://evil.local/a.png', 'file', winOpts), /not a URI/);
  assert.throws(
    () => resolveLocalUserPath('\\\\.\\PhysicalDrive0', 'file', winOpts),
    /device namespaces/
  );
  assert.throws(
    () => resolveLocalUserPath('D:\\bad|file?.png', 'file', winOpts),
    /invalid Windows filename characters/
  );
  assert.throws(
    () => resolveLocalUserPath('C:\\Windows\\System32\\cmd.exe', 'file', winOpts),
    /protected Windows system directory/
  );
});

test('Runtime config persistence and real host environment probe work end-to-end', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'runtime-env-test-'));
  try {
    const cfgPath = path.join(tmpDir, 'runtime_config.json');
    saveRuntimePathsConfig(cfgPath, {
      pythonPath: '  ',
      ffmpegPath: '',
    });
    assert.deepEqual(loadRuntimePathsConfig(cfgPath), {});

    const status = await inspectRuntimeEnvironment({
      rootDir: process.cwd(),
      configPath: cfgPath,
    });
    assert.equal(status.ok, true);
    assert.equal(status.python.ok, true);
    assert.ok(status.python.version);
    assert.equal(status.ffmpeg.ok, true);
    assert.equal(status.ffprobe.ok, true);

    // Real file with spaces, Unicode, #, &, and parentheses on disk
    const specialDir = path.join(tmpDir, 'Chủ đề (5) & #1');
    fs.mkdirSync(specialDir, {recursive: true});
    const specialFile = path.join(specialDir, 'voice (bài đọc) #1 & 2.mp3');
    fs.writeFileSync(specialFile, 'stub');

    assert.equal(
      resolveLocalUserPath(specialDir, 'dir', {rootDir: process.cwd(), mustExist: true}),
      specialDir
    );
    assert.equal(
      resolveLocalUserPath(specialFile, 'file', {rootDir: process.cwd(), mustExist: true}),
      specialFile
    );
  } finally {
    fs.rmSync(tmpDir, {recursive: true, force: true});
  }
});
