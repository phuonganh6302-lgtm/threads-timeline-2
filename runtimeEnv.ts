import {execFile} from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import {promisify} from 'node:util';

const execFilePromise = promisify(execFile);

export const MIN_PYTHON_MAJOR = 3;
export const MIN_PYTHON_MINOR = 10;

export interface ExecResult {
  stdout: string;
  stderr: string;
}

export type ExecRunner = (
  file: string,
  args: string[],
  options?: {cwd?: string; timeout?: number; maxBuffer?: number; env?: NodeJS.ProcessEnv; windowsHide?: boolean}
) => Promise<ExecResult>;

export interface RuntimePathsConfig {
  pythonPath?: string;
  ffmpegPath?: string;
  ffprobePath?: string;
}

export interface PythonCandidate {
  command: string;
  prefixArgs: string[];
  source: 'configured' | 'py_launcher' | 'path_python' | 'os_fallback';
  label: string;
}

export interface PythonAttempt {
  label: string;
  command: string;
  args: string[];
  source: PythonCandidate['source'];
  ok: boolean;
  version?: string;
  executablePath?: string;
  isWindowsStoreAlias?: boolean;
  reason?: string;
}

export interface PythonResolutionResult {
  ok: boolean;
  command?: string;
  prefixArgs: string[];
  executablePath?: string;
  version?: string;
  source?: PythonCandidate['source'];
  windowsStoreAliasDetected: boolean;
  error?: string;
  installInstructions?: string[];
  attempts: PythonAttempt[];
}

export interface ToolDetectionAttempt {
  label: string;
  command: string;
  source: 'configured' | 'sibling' | 'path' | 'os_fallback';
  ok: boolean;
  version?: string;
  executablePath?: string;
  reason?: string;
}

export interface SingleToolStatus {
  tool: 'ffmpeg' | 'ffprobe';
  ok: boolean;
  command?: string;
  executablePath?: string;
  version?: string;
  source?: ToolDetectionAttempt['source'];
  error?: string;
  configInstructions?: string[];
  attempts: ToolDetectionAttempt[];
}

export interface FfmpegToolsStatus {
  ok: boolean;
  ffmpeg: SingleToolStatus;
  ffprobe: SingleToolStatus;
  error?: string;
}

export interface FullEnvironmentStatus {
  ok: boolean;
  platform: NodeJS.Platform;
  python: PythonResolutionResult;
  ffmpeg: SingleToolStatus;
  ffprobe: SingleToolStatus;
  config: RuntimePathsConfig;
  checkedAt: string;
}

export interface ResolveEnvOptions {
  platform?: NodeJS.Platform;
  env?: NodeJS.ProcessEnv;
  rootDir?: string;
  configPath?: string;
  configuredPythonPath?: string;
  configuredFfmpegPath?: string;
  configuredFfprobePath?: string;
  execRunner?: ExecRunner;
  fileExists?: (filePath: string) => boolean;
}

export interface PathValidationOptions {
  rootDir: string;
  mustExist?: boolean;
  platform?: NodeJS.Platform;
  statFn?: (targetPath: string) => {isFile: () => boolean; isDirectory: () => boolean};
  existsFn?: (targetPath: string) => boolean;
}

const PYTHON_PROBE_SCRIPT = [
  'import json, sys',
  'print(json.dumps({',
  '  "executable": sys.executable,',
  '  "major": sys.version_info[0],',
  '  "minor": sys.version_info[1],',
  '  "micro": sys.version_info[2],',
  '  "version": f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"',
  '}))',
].join('\n');

const STORE_ALIAS_RE =
  /Microsoft Store|Manage App Execution Aliases|Python was not found|run without arguments to install/i;
const WINDOWS_APPS_PATH_RE = /[\\/]Microsoft[\\/]WindowsApps(?:[\\/]|$)/i;

export const defaultExecRunner: ExecRunner = async (file, args, options = {}) => {
  const res = await execFilePromise(file, args, {
    cwd: options.cwd,
    timeout: options.timeout ?? 5000,
    maxBuffer: options.maxBuffer ?? 2 * 1024 * 1024,
    env: options.env,
    windowsHide: options.windowsHide ?? true,
    encoding: 'utf8',
  });
  return {
    stdout: String(res.stdout ?? ''),
    stderr: String(res.stderr ?? ''),
  };
};

export function loadRuntimePathsConfig(configPath: string): RuntimePathsConfig {
  try {
    if (!fs.existsSync(configPath) || !fs.statSync(configPath).isFile()) {
      return {};
    }
    const raw = JSON.parse(fs.readFileSync(configPath, 'utf-8')) as Record<string, unknown>;
    const result: RuntimePathsConfig = {};
    if (typeof raw.pythonPath === 'string' && raw.pythonPath.trim()) {
      result.pythonPath = raw.pythonPath.trim();
    }
    if (typeof raw.ffmpegPath === 'string' && raw.ffmpegPath.trim()) {
      result.ffmpegPath = raw.ffmpegPath.trim();
    }
    if (typeof raw.ffprobePath === 'string' && raw.ffprobePath.trim()) {
      result.ffprobePath = raw.ffprobePath.trim();
    }
    return result;
  } catch {
    return {};
  }
}

export function saveRuntimePathsConfig(configPath: string, config: RuntimePathsConfig): RuntimePathsConfig {
  const sanitized: RuntimePathsConfig = {};
  for (const key of ['pythonPath', 'ffmpegPath', 'ffprobePath'] as const) {
    const val = config[key];
    if (typeof val === 'string' && val.trim()) {
      const cleaned = val.trim();
      if (/[\0\r\n]/.test(cleaned)) {
        throw new Error(`Invalid control character in ${key}.`);
      }
      sanitized[key] = cleaned;
    }
  }
  fs.mkdirSync(path.dirname(configPath), {recursive: true});
  fs.writeFileSync(configPath, JSON.stringify(sanitized, null, 2) + '\n', 'utf-8');
  return sanitized;
}

function getEnvCaseInsensitive(env: NodeJS.ProcessEnv, key: string): string {
  if (env[key] !== undefined) return String(env[key]);
  const lower = key.toLowerCase();
  for (const [k, v] of Object.entries(env)) {
    if (k.toLowerCase() === lower && v !== undefined) {
      return String(v);
    }
  }
  return '';
}

function parseConfiguredPythonCandidate(rawConfigured: string): PythonCandidate {
  const cleaned = rawConfigured.trim();
  const pyLauncherMatch = cleaned.match(/^(py(?:\.exe)?)\s+(-3(?:\.\d+)?)$/i);
  if (pyLauncherMatch) {
    return {
      command: pyLauncherMatch[1],
      prefixArgs: [pyLauncherMatch[2]],
      source: 'configured',
      label: `${pyLauncherMatch[1]} ${pyLauncherMatch[2]} (configured)`,
    };
  }
  return {
    command: cleaned,
    prefixArgs: [],
    source: 'configured',
    label: `${cleaned} (configured)`,
  };
}

function buildWindowsPythonFallbackPaths(
  env: NodeJS.ProcessEnv,
  fileExists: (p: string) => boolean
): string[] {
  const pWin = path.win32;
  const localAppData = getEnvCaseInsensitive(env, 'LOCALAPPDATA');
  const programFiles = getEnvCaseInsensitive(env, 'ProgramFiles') || 'C:\\Program Files';
  const versions = ['Python313', 'Python312', 'Python311', 'Python310'];
  const candidates: string[] = [];

  if (localAppData) {
    for (const ver of versions) {
      candidates.push(pWin.join(localAppData, 'Programs', 'Python', ver, 'python.exe'));
    }
  }
  for (const ver of versions) {
    candidates.push(pWin.join(programFiles, ver, 'python.exe'));
    candidates.push(pWin.join('C:\\', ver, 'python.exe'));
  }

  return candidates.filter((candidate) => fileExists(candidate));
}

export function buildPythonCandidates(options: ResolveEnvOptions = {}): PythonCandidate[] {
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;
  const fileExists = options.fileExists ?? fs.existsSync;

  const savedConfig = options.configPath ? loadRuntimePathsConfig(options.configPath) : {};
  const configuredRaw = (
    options.configuredPythonPath ||
    savedConfig.pythonPath ||
    getEnvCaseInsensitive(env, 'THREADS_PYTHON_PATH') ||
    getEnvCaseInsensitive(env, 'PYTHON_EXECUTABLE')
  ).trim();

  const candidates: PythonCandidate[] = [];
  const seenKeys = new Set<string>();
  const addCandidate = (cand: PythonCandidate) => {
    const key = `${cand.command}\0${cand.prefixArgs.join('\0')}`;
    if (!seenKeys.has(key)) {
      seenKeys.add(key);
      candidates.push(cand);
    }
  };

  if (configuredRaw) {
    addCandidate(parseConfiguredPythonCandidate(configuredRaw));
  }

  if (platform === 'win32') {
    addCandidate({
      command: 'py',
      prefixArgs: ['-3'],
      source: 'py_launcher',
      label: 'py -3 (Windows Python Launcher)',
    });
    addCandidate({
      command: 'python',
      prefixArgs: [],
      source: 'path_python',
      label: 'python',
    });
    addCandidate({
      command: 'python3',
      prefixArgs: [],
      source: 'os_fallback',
      label: 'python3',
    });
    for (const winExe of buildWindowsPythonFallbackPaths(env, fileExists)) {
      addCandidate({
        command: winExe,
        prefixArgs: [],
        source: 'os_fallback',
        label: winExe,
      });
    }
  } else {
    addCandidate({
      command: 'python3',
      prefixArgs: [],
      source: 'os_fallback',
      label: 'python3',
    });
    addCandidate({
      command: 'python',
      prefixArgs: [],
      source: 'path_python',
      label: 'python',
    });
    for (const posixExe of ['/usr/bin/python3', '/usr/local/bin/python3', '/opt/homebrew/bin/python3']) {
      if (fileExists(posixExe)) {
        addCandidate({
          command: posixExe,
          prefixArgs: [],
          source: 'os_fallback',
          label: posixExe,
        });
      }
    }
  }

  return candidates;
}

export async function resolvePythonRuntime(
  options: ResolveEnvOptions = {}
): Promise<PythonResolutionResult> {
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;
  const execRunner = options.execRunner ?? defaultExecRunner;
  const candidates = buildPythonCandidates(options);
  const attempts: PythonAttempt[] = [];
  let windowsStoreAliasDetected = false;

  for (const cand of candidates) {
    const probeArgs = [...cand.prefixArgs, '-c', PYTHON_PROBE_SCRIPT];
    try {
      const res = await execRunner(cand.command, probeArgs, {
        cwd: options.rootDir,
        env,
        timeout: 5000,
        windowsHide: true,
      });
      const combined = `${res.stdout}\n${res.stderr}`.trim();
      if (STORE_ALIAS_RE.test(combined)) {
        windowsStoreAliasDetected = true;
        attempts.push({
          label: cand.label,
          command: cand.command,
          args: probeArgs,
          source: cand.source,
          ok: false,
          isWindowsStoreAlias: true,
          reason:
            'Windows Microsoft Store execution alias intercepted the command (Python is not actually installed).',
        });
        continue;
      }

      const rawJsonLine = res.stdout.trim().split(/\r?\n/).pop() || '';
      const parsed = JSON.parse(rawJsonLine) as {
        executable?: string;
        major?: number;
        minor?: number;
        micro?: number;
        version?: string;
      };

      const major = Number(parsed.major);
      const minor = Number(parsed.minor);
      const version = String(parsed.version || `${major}.${minor}.${parsed.micro ?? 0}`);
      const executablePath = typeof parsed.executable === 'string' && parsed.executable.trim()
        ? parsed.executable.trim()
        : cand.command;

      if (!Number.isInteger(major) || !Number.isInteger(minor)) {
        attempts.push({
          label: cand.label,
          command: cand.command,
          args: probeArgs,
          source: cand.source,
          ok: false,
          reason: `Invalid Python probe response: ${rawJsonLine || '(empty)'}`,
        });
        continue;
      }

      if (major !== MIN_PYTHON_MAJOR || minor < MIN_PYTHON_MINOR) {
        attempts.push({
          label: cand.label,
          command: cand.command,
          args: probeArgs,
          source: cand.source,
          ok: false,
          version,
          executablePath,
          reason: `Python ${version} found, but Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ is required.`,
        });
        continue;
      }

      attempts.push({
        label: cand.label,
        command: cand.command,
        args: probeArgs,
        source: cand.source,
        ok: true,
        version,
        executablePath,
      });

      return {
        ok: true,
        command: cand.command,
        prefixArgs: cand.prefixArgs,
        executablePath,
        version,
        source: cand.source,
        windowsStoreAliasDetected,
        attempts,
      };
    } catch (err: unknown) {
      const e = err as {code?: string | number; stdout?: string; stderr?: string; message?: string};
      const combined = `${e.stderr ?? ''}\n${e.stdout ?? ''}\n${e.message ?? ''}`.trim();
      const isStoreAlias =
        STORE_ALIAS_RE.test(combined) ||
        (platform === 'win32' && WINDOWS_APPS_PATH_RE.test(cand.command)) ||
        (platform === 'win32' && String(e.code) === '9009');

      if (isStoreAlias) {
        windowsStoreAliasDetected = true;
      }

      attempts.push({
        label: cand.label,
        command: cand.command,
        args: probeArgs,
        source: cand.source,
        ok: false,
        isWindowsStoreAlias: isStoreAlias,
        reason: isStoreAlias
          ? 'Microsoft Store Python execution alias detected (Python is not installed).'
          : combined || 'Executable failed to run.',
      });
    }
  }

  const installInstructions =
    platform === 'win32'
      ? [
          '1. Download and install Python 3.10+ (recommended 3.11 or 3.12) from https://www.python.org/downloads/windows/.',
          '2. In the installer, check "Add python.exe to PATH" and keep "py launcher" enabled.',
          ...(windowsStoreAliasDetected
            ? [
                '3. Microsoft Store alias was detected: Open Windows Settings -> Apps -> Advanced app settings -> App execution aliases, and turn OFF "App Installer (python.exe / python3.exe)".',
              ]
            : []),
          '4. Restart the application, or specify your exact python.exe path in Runtime Environment Settings.',
        ]
      : [
          `1. Install Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ and ensure python3 is available on PATH.`,
          '2. Or configure a custom Python executable path via THREADS_PYTHON_PATH or Runtime Environment Settings.',
        ];

  const errorLines = [
    `Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ runtime was not found or failed verification.`,
    ...(windowsStoreAliasDetected
      ? ['Detected Windows Microsoft Store execution alias instead of a real Python installation.']
      : []),
    ...installInstructions,
  ];

  return {
    ok: false,
    prefixArgs: [],
    windowsStoreAliasDetected,
    error: errorLines.join('\n'),
    installInstructions,
    attempts,
  };
}

function buildWindowsToolFallbackPaths(
  tool: 'ffmpeg' | 'ffprobe',
  env: NodeJS.ProcessEnv,
  fileExists: (p: string) => boolean
): string[] {
  const pWin = path.win32;
  const exeName = `${tool}.exe`;
  const localAppData = getEnvCaseInsensitive(env, 'LOCALAPPDATA');
  const userProfile = getEnvCaseInsensitive(env, 'USERPROFILE');
  const programFiles = getEnvCaseInsensitive(env, 'ProgramFiles') || 'C:\\Program Files';
  const programData = getEnvCaseInsensitive(env, 'ProgramData') || 'C:\\ProgramData';

  const candidates = [
    pWin.join('C:\\', 'ffmpeg', 'bin', exeName),
    pWin.join(programFiles, 'ffmpeg', 'bin', exeName),
    pWin.join(programData, 'chocolatey', 'bin', exeName),
  ];
  if (localAppData) {
    candidates.push(pWin.join(localAppData, 'Microsoft', 'WinGet', 'Links', exeName));
  }
  if (userProfile) {
    candidates.push(pWin.join(userProfile, 'scoop', 'shims', exeName));
  }
  return candidates.filter((c) => fileExists(c));
}

async function detectSingleFfmpegTool(
  tool: 'ffmpeg' | 'ffprobe',
  options: ResolveEnvOptions,
  siblingBaseCommand?: string
): Promise<SingleToolStatus> {
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;
  const execRunner = options.execRunner ?? defaultExecRunner;
  const fileExists = options.fileExists ?? fs.existsSync;
  const pApi = platform === 'win32' ? path.win32 : path.posix;

  const savedConfig = options.configPath ? loadRuntimePathsConfig(options.configPath) : {};
  const configuredRaw = (
    tool === 'ffmpeg'
      ? options.configuredFfmpegPath || savedConfig.ffmpegPath || getEnvCaseInsensitive(env, 'FFMPEG_PATH')
      : options.configuredFfprobePath || savedConfig.ffprobePath || getEnvCaseInsensitive(env, 'FFPROBE_PATH')
  ).trim();

  const candidates: Array<{command: string; source: ToolDetectionAttempt['source']; label: string}> = [];
  const seen = new Set<string>();
  const add = (command: string, source: ToolDetectionAttempt['source'], label: string) => {
    if (!seen.has(command)) {
      seen.add(command);
      candidates.push({command, source, label});
    }
  };

  if (configuredRaw) {
    add(configuredRaw, 'configured', `${configuredRaw} (configured)`);
  }

  if (siblingBaseCommand && (siblingBaseCommand.includes('/') || siblingBaseCommand.includes('\\'))) {
    const siblingName = platform === 'win32' ? `${tool}.exe` : tool;
    const siblingPath = pApi.join(pApi.dirname(siblingBaseCommand), siblingName);
    if (fileExists(siblingPath)) {
      add(siblingPath, 'sibling', `${siblingPath} (sibling)`);
    }
  }

  add(tool, 'path', tool);

  if (platform === 'win32') {
    for (const winPath of buildWindowsToolFallbackPaths(tool, env, fileExists)) {
      add(winPath, 'os_fallback', winPath);
    }
  } else {
    for (const posixPath of [`/usr/bin/${tool}`, `/usr/local/bin/${tool}`, `/opt/homebrew/bin/${tool}`]) {
      if (fileExists(posixPath)) {
        add(posixPath, 'os_fallback', posixPath);
      }
    }
  }

  const attempts: ToolDetectionAttempt[] = [];
  const versionRe = new RegExp(`${tool}\\s+version\\s+([^\\s]+)`, 'i');

  for (const cand of candidates) {
    try {
      const res = await execRunner(cand.command, ['-version'], {
        cwd: options.rootDir,
        env,
        timeout: 5000,
        windowsHide: true,
      });
      const firstLine = res.stdout.trim().split(/\r?\n/)[0] || '';
      const match = firstLine.match(versionRe);
      if (!match) {
        attempts.push({
          label: cand.label,
          command: cand.command,
          source: cand.source,
          ok: false,
          reason: `Unexpected '${tool} -version' output: ${firstLine || res.stderr.trim() || '(empty)'}`,
        });
        continue;
      }

      attempts.push({
        label: cand.label,
        command: cand.command,
        source: cand.source,
        ok: true,
        version: match[1],
        executablePath: cand.command,
      });

      return {
        tool,
        ok: true,
        command: cand.command,
        executablePath: cand.command,
        version: match[1],
        source: cand.source,
        attempts,
      };
    } catch (err: unknown) {
      const e = err as {stderr?: string; message?: string};
      attempts.push({
        label: cand.label,
        command: cand.command,
        source: cand.source,
        ok: false,
        reason: [e.stderr, e.message].filter(Boolean).join(' ').trim() || `Failed to execute ${tool}`,
      });
    }
  }

  const configInstructions =
    platform === 'win32'
      ? [
          `1. Install FFmpeg (which includes ${tool}.exe) — e.g. via "winget install Gyan.FFmpeg" or extract from https://www.gyan.dev/ffmpeg/builds/ into C:\\ffmpeg\\bin.`,
          `2. Add C:\\ffmpeg\\bin to your Windows PATH, or set the exact path to ${tool}.exe in Runtime Environment Settings.`,
        ]
      : [
          `1. Install ${tool} and ensure it is on PATH, or configure ${tool.toUpperCase()}_PATH.`,
        ];

  return {
    tool,
    ok: false,
    error: `${tool} executable was not found or failed to run.\n${configInstructions.join('\n')}`,
    configInstructions,
    attempts,
  };
}

export async function detectFfmpegTools(options: ResolveEnvOptions = {}): Promise<FfmpegToolsStatus> {
  const ffmpeg = await detectSingleFfmpegTool('ffmpeg', options);
  const ffprobe = await detectSingleFfmpegTool(
    'ffprobe',
    options,
    ffmpeg.ok ? ffmpeg.executablePath : undefined
  );
  const ok = ffmpeg.ok && ffprobe.ok;
  const errors = [ffmpeg.error, ffprobe.error].filter(Boolean);
  return {
    ok,
    ffmpeg,
    ffprobe,
    error: errors.length > 0 ? errors.join('\n\n') : undefined,
  };
}

export async function inspectRuntimeEnvironment(
  options: ResolveEnvOptions = {}
): Promise<FullEnvironmentStatus> {
  const platform = options.platform ?? process.platform;
  const config = options.configPath ? loadRuntimePathsConfig(options.configPath) : {};
  const [python, tools] = await Promise.all([
    resolvePythonRuntime(options),
    detectFfmpegTools(options),
  ]);
  return {
    ok: python.ok && tools.ok,
    platform,
    python,
    ffmpeg: tools.ffmpeg,
    ffprobe: tools.ffprobe,
    config,
    checkedAt: new Date().toISOString(),
  };
}

export function buildChildProcessEnv(
  baseEnv: NodeJS.ProcessEnv,
  tools: FfmpegToolsStatus,
  platform: NodeJS.Platform = process.platform
): NodeJS.ProcessEnv {
  const nextEnv: NodeJS.ProcessEnv = {...baseEnv};
  const pApi = platform === 'win32' ? path.win32 : path.posix;
  const delim = platform === 'win32' ? ';' : ':';
  const extraDirs: string[] = [];

  for (const status of [tools.ffmpeg, tools.ffprobe]) {
    if (status.ok && status.executablePath && (status.executablePath.includes('/') || status.executablePath.includes('\\'))) {
      const dir = pApi.dirname(status.executablePath);
      if (dir && !extraDirs.includes(dir)) {
        extraDirs.push(dir);
      }
    }
  }

  if (extraDirs.length > 0) {
    const pathKey = Object.keys(nextEnv).find((k) => k.toLowerCase() === 'path') || 'PATH';
    const currentPath = nextEnv[pathKey] || '';
    nextEnv[pathKey] = currentPath ? `${extraDirs.join(delim)}${delim}${currentPath}` : extraDirs.join(delim);
  }

  nextEnv.PYTHONUTF8 = '1';
  nextEnv.PYTHONIOENCODING = 'utf-8';
  return nextEnv;
}

const URI_SCHEME_RE = /^[a-zA-Z][a-zA-Z0-9+.-]{1,}:/;
const WINDOWS_DRIVE_ABS_RE = /^[a-zA-Z]:[\\/]/;
const WINDOWS_INVALID_BODY_CHARS_RE = /[<>"|?*]/;
const WINDOWS_BLOCKED_PREFIXES_RE = /^([a-zA-Z]:)?[\\/](Windows|System Volume Information|\$Recycle\.Bin)([\\/]|$)/i;
const POSIX_BLOCKED_PREFIXES_RE = /^\/(etc|proc|sys|dev|boot|sbin|usr\/sbin)(\/|$)/;

function isAbsoluteForPlatform(raw: string, platform: NodeJS.Platform): boolean {
  if (platform === 'win32') {
    return WINDOWS_DRIVE_ABS_RE.test(raw) || raw.startsWith('\\\\');
  }
  return path.posix.isAbsolute(raw);
}

export function resolveLocalUserPath(
  rawInput: string,
  expectedKind: 'file' | 'dir',
  options: PathValidationOptions
): string {
  const cleaned = String(rawInput ?? '').trim();
  const label = expectedKind === 'file' ? 'Media path' : 'Directory path';

  if (!cleaned) {
    throw new Error(`${label} cannot be empty.`);
  }
  if (/[\0\x01-\x1f]/.test(cleaned)) {
    throw new Error(`${label} contains invalid control characters.`);
  }
  if (URI_SCHEME_RE.test(cleaned)) {
    throw new Error(`${label} must be a local filesystem path, not a URI: ${rawInput}`);
  }
  if (cleaned.startsWith('\\\\.\\') || cleaned.startsWith('\\\\?\\')) {
    throw new Error(`${label} cannot target Windows device namespaces: ${rawInput}`);
  }

  const platform = options.platform ?? process.platform;
  const pApi = platform === 'win32' ? path.win32 : path.posix;
  const normalizedRoot = pApi.resolve(options.rootDir);
  const existsFn = options.existsFn ?? fs.existsSync;
  const statFn = options.statFn ?? fs.statSync;

  let resolved: string;
  if (isAbsoluteForPlatform(cleaned, platform)) {
    if (platform === 'win32' && !WINDOWS_DRIVE_ABS_RE.test(cleaned) && !cleaned.startsWith('\\\\')) {
      throw new Error(`${label} must specify a drive letter (e.g. C:\\, D:\\, E:\\) or valid absolute path: ${rawInput}`);
    }
    const body = WINDOWS_DRIVE_ABS_RE.test(cleaned) ? cleaned.slice(2) : cleaned;
    if (platform === 'win32' && WINDOWS_INVALID_BODY_CHARS_RE.test(body)) {
      throw new Error(`${label} contains invalid Windows filename characters: ${rawInput}`);
    }
    resolved = pApi.resolve(cleaned);
  } else {
    if (WINDOWS_INVALID_BODY_CHARS_RE.test(cleaned)) {
      throw new Error(`${label} contains invalid filename characters: ${rawInput}`);
    }
    resolved = pApi.resolve(normalizedRoot, cleaned);
    if (!resolved.startsWith(normalizedRoot + pApi.sep) && resolved !== normalizedRoot) {
      throw new Error(`Relative ${expectedKind} path cannot escape project workspace: ${rawInput}`);
    }
  }

  const checkProtected = (target: string) => {
    if (platform === 'win32') {
      if (WINDOWS_BLOCKED_PREFIXES_RE.test(target)) {
        throw new Error(`Access to protected Windows system directory is not allowed: ${rawInput}`);
      }
    } else {
      if (POSIX_BLOCKED_PREFIXES_RE.test(target)) {
        throw new Error(`Access to protected system path is not allowed: ${rawInput}`);
      }
    }
  };
  checkProtected(resolved);

  const mustExist = options.mustExist ?? true;
  if (mustExist) {
    if (!existsFn(resolved)) {
      throw new Error(`${expectedKind === 'file' ? 'Media file' : 'Directory'} not found: ${resolved}`);
    }
    const st = statFn(resolved);
    if (expectedKind === 'file' && !st.isFile()) {
      throw new Error(`Expected a regular file, got non-file path: ${resolved}`);
    }
    if (expectedKind === 'dir' && !st.isDirectory()) {
      throw new Error(`Expected a directory, got non-directory path: ${resolved}`);
    }
    if (!options.statFn && !options.existsFn) {
      try {
        checkProtected(fs.realpathSync(resolved));
      } catch (err) {
        if (err instanceof Error && err.message.startsWith('Access to protected')) {
          throw err;
        }
      }
    }
  }

  return resolved;
}
