// server.ts
import express from "express";
import { execFile as execFile2 } from "node:child_process";
import fs2 from "node:fs";
import http from "node:http";
import os from "node:os";
import path3 from "node:path";
import { fileURLToPath } from "node:url";
import { promisify as promisify2 } from "node:util";

// runtimeEnv.ts
import { execFile } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
var execFilePromise = promisify(execFile);
var MIN_PYTHON_MAJOR = 3;
var MIN_PYTHON_MINOR = 10;
var PYTHON_PROBE_SCRIPT = [
  "import json, sys",
  "print(json.dumps({",
  '  "executable": sys.executable,',
  '  "major": sys.version_info[0],',
  '  "minor": sys.version_info[1],',
  '  "micro": sys.version_info[2],',
  '  "version": f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"',
  "}))"
].join("\n");
var STORE_ALIAS_RE = /Microsoft Store|Manage App Execution Aliases|Python was not found|run without arguments to install/i;
var WINDOWS_APPS_PATH_RE = /[\\/]Microsoft[\\/]WindowsApps(?:[\\/]|$)/i;
var defaultExecRunner = async (file, args, options = {}) => {
  const res = await execFilePromise(file, args, {
    cwd: options.cwd,
    timeout: options.timeout ?? 5e3,
    maxBuffer: options.maxBuffer ?? 2 * 1024 * 1024,
    env: options.env,
    windowsHide: options.windowsHide ?? true,
    encoding: "utf8"
  });
  return {
    stdout: String(res.stdout ?? ""),
    stderr: String(res.stderr ?? "")
  };
};
function loadRuntimePathsConfig(configPath) {
  try {
    if (!fs.existsSync(configPath) || !fs.statSync(configPath).isFile()) {
      return {};
    }
    const raw = JSON.parse(fs.readFileSync(configPath, "utf-8"));
    const result = {};
    if (typeof raw.pythonPath === "string" && raw.pythonPath.trim()) {
      result.pythonPath = raw.pythonPath.trim();
    }
    if (typeof raw.ffmpegPath === "string" && raw.ffmpegPath.trim()) {
      result.ffmpegPath = raw.ffmpegPath.trim();
    }
    if (typeof raw.ffprobePath === "string" && raw.ffprobePath.trim()) {
      result.ffprobePath = raw.ffprobePath.trim();
    }
    return result;
  } catch {
    return {};
  }
}
function saveRuntimePathsConfig(configPath, config) {
  const sanitized = {};
  for (const key of ["pythonPath", "ffmpegPath", "ffprobePath"]) {
    const val = config[key];
    if (typeof val === "string" && val.trim()) {
      const cleaned = val.trim();
      if (/[\0\r\n]/.test(cleaned)) {
        throw new Error(`Invalid control character in ${key}.`);
      }
      sanitized[key] = cleaned;
    }
  }
  fs.mkdirSync(path.dirname(configPath), { recursive: true });
  fs.writeFileSync(configPath, JSON.stringify(sanitized, null, 2) + "\n", "utf-8");
  return sanitized;
}
function getEnvCaseInsensitive(env, key) {
  if (env[key] !== void 0) return String(env[key]);
  const lower = key.toLowerCase();
  for (const [k, v] of Object.entries(env)) {
    if (k.toLowerCase() === lower && v !== void 0) {
      return String(v);
    }
  }
  return "";
}
function parseConfiguredPythonCandidate(rawConfigured) {
  const cleaned = rawConfigured.trim();
  const pyLauncherMatch = cleaned.match(/^(py(?:\.exe)?)\s+(-3(?:\.\d+)?)$/i);
  if (pyLauncherMatch) {
    return {
      command: pyLauncherMatch[1],
      prefixArgs: [pyLauncherMatch[2]],
      source: "configured",
      label: `${pyLauncherMatch[1]} ${pyLauncherMatch[2]} (configured)`
    };
  }
  return {
    command: cleaned,
    prefixArgs: [],
    source: "configured",
    label: `${cleaned} (configured)`
  };
}
function buildWindowsPythonFallbackPaths(env, fileExists) {
  const pWin = path.win32;
  const localAppData = getEnvCaseInsensitive(env, "LOCALAPPDATA");
  const programFiles = getEnvCaseInsensitive(env, "ProgramFiles") || "C:\\Program Files";
  const versions = ["Python313", "Python312", "Python311", "Python310"];
  const candidates = [];
  if (localAppData) {
    for (const ver of versions) {
      candidates.push(pWin.join(localAppData, "Programs", "Python", ver, "python.exe"));
    }
  }
  for (const ver of versions) {
    candidates.push(pWin.join(programFiles, ver, "python.exe"));
    candidates.push(pWin.join("C:\\", ver, "python.exe"));
  }
  return candidates.filter((candidate) => fileExists(candidate));
}
function buildPythonCandidates(options = {}) {
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;
  const fileExists = options.fileExists ?? fs.existsSync;
  const savedConfig = options.configPath ? loadRuntimePathsConfig(options.configPath) : {};
  const configuredRaw = (options.configuredPythonPath || savedConfig.pythonPath || getEnvCaseInsensitive(env, "THREADS_PYTHON_PATH") || getEnvCaseInsensitive(env, "PYTHON_EXECUTABLE")).trim();
  const candidates = [];
  const seenKeys = /* @__PURE__ */ new Set();
  const addCandidate = (cand) => {
    const key = `${cand.command}\0${cand.prefixArgs.join("\0")}`;
    if (!seenKeys.has(key)) {
      seenKeys.add(key);
      candidates.push(cand);
    }
  };
  if (configuredRaw) {
    addCandidate(parseConfiguredPythonCandidate(configuredRaw));
  }
  if (platform === "win32") {
    addCandidate({
      command: "py",
      prefixArgs: ["-3"],
      source: "py_launcher",
      label: "py -3 (Windows Python Launcher)"
    });
    addCandidate({
      command: "python",
      prefixArgs: [],
      source: "path_python",
      label: "python"
    });
    addCandidate({
      command: "python3",
      prefixArgs: [],
      source: "os_fallback",
      label: "python3"
    });
    for (const winExe of buildWindowsPythonFallbackPaths(env, fileExists)) {
      addCandidate({
        command: winExe,
        prefixArgs: [],
        source: "os_fallback",
        label: winExe
      });
    }
  } else {
    addCandidate({
      command: "python3",
      prefixArgs: [],
      source: "os_fallback",
      label: "python3"
    });
    addCandidate({
      command: "python",
      prefixArgs: [],
      source: "path_python",
      label: "python"
    });
    for (const posixExe of ["/usr/bin/python3", "/usr/local/bin/python3", "/opt/homebrew/bin/python3"]) {
      if (fileExists(posixExe)) {
        addCandidate({
          command: posixExe,
          prefixArgs: [],
          source: "os_fallback",
          label: posixExe
        });
      }
    }
  }
  return candidates;
}
async function resolvePythonRuntime(options = {}) {
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;
  const execRunner = options.execRunner ?? defaultExecRunner;
  const candidates = buildPythonCandidates(options);
  const attempts = [];
  let windowsStoreAliasDetected = false;
  for (const cand of candidates) {
    const probeArgs = [...cand.prefixArgs, "-c", PYTHON_PROBE_SCRIPT];
    try {
      const res = await execRunner(cand.command, probeArgs, {
        cwd: options.rootDir,
        env,
        timeout: 5e3,
        windowsHide: true
      });
      const combined = `${res.stdout}
${res.stderr}`.trim();
      if (STORE_ALIAS_RE.test(combined)) {
        windowsStoreAliasDetected = true;
        attempts.push({
          label: cand.label,
          command: cand.command,
          args: probeArgs,
          source: cand.source,
          ok: false,
          isWindowsStoreAlias: true,
          reason: "Windows Microsoft Store execution alias intercepted the command (Python is not actually installed)."
        });
        continue;
      }
      const rawJsonLine = res.stdout.trim().split(/\r?\n/).pop() || "";
      const parsed = JSON.parse(rawJsonLine);
      const major = Number(parsed.major);
      const minor = Number(parsed.minor);
      const version = String(parsed.version || `${major}.${minor}.${parsed.micro ?? 0}`);
      const executablePath = typeof parsed.executable === "string" && parsed.executable.trim() ? parsed.executable.trim() : cand.command;
      if (!Number.isInteger(major) || !Number.isInteger(minor)) {
        attempts.push({
          label: cand.label,
          command: cand.command,
          args: probeArgs,
          source: cand.source,
          ok: false,
          reason: `Invalid Python probe response: ${rawJsonLine || "(empty)"}`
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
          reason: `Python ${version} found, but Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ is required.`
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
        executablePath
      });
      return {
        ok: true,
        command: cand.command,
        prefixArgs: cand.prefixArgs,
        executablePath,
        version,
        source: cand.source,
        windowsStoreAliasDetected,
        attempts
      };
    } catch (err) {
      const e = err;
      const combined = `${e.stderr ?? ""}
${e.stdout ?? ""}
${e.message ?? ""}`.trim();
      const isStoreAlias = STORE_ALIAS_RE.test(combined) || platform === "win32" && WINDOWS_APPS_PATH_RE.test(cand.command) || platform === "win32" && String(e.code) === "9009";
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
        reason: isStoreAlias ? "Microsoft Store Python execution alias detected (Python is not installed)." : combined || "Executable failed to run."
      });
    }
  }
  const installInstructions = platform === "win32" ? [
    "1. Download and install Python 3.10+ (recommended 3.11 or 3.12) from https://www.python.org/downloads/windows/.",
    '2. In the installer, check "Add python.exe to PATH" and keep "py launcher" enabled.',
    ...windowsStoreAliasDetected ? [
      '3. Microsoft Store alias was detected: Open Windows Settings -> Apps -> Advanced app settings -> App execution aliases, and turn OFF "App Installer (python.exe / python3.exe)".'
    ] : [],
    "4. Restart the application, or specify your exact python.exe path in Runtime Environment Settings."
  ] : [
    `1. Install Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ and ensure python3 is available on PATH.`,
    "2. Or configure a custom Python executable path via THREADS_PYTHON_PATH or Runtime Environment Settings."
  ];
  const errorLines = [
    `Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ runtime was not found or failed verification.`,
    ...windowsStoreAliasDetected ? ["Detected Windows Microsoft Store execution alias instead of a real Python installation."] : [],
    ...installInstructions
  ];
  return {
    ok: false,
    prefixArgs: [],
    windowsStoreAliasDetected,
    error: errorLines.join("\n"),
    installInstructions,
    attempts
  };
}
function buildWindowsToolFallbackPaths(tool, env, fileExists) {
  const pWin = path.win32;
  const exeName = `${tool}.exe`;
  const localAppData = getEnvCaseInsensitive(env, "LOCALAPPDATA");
  const userProfile = getEnvCaseInsensitive(env, "USERPROFILE");
  const programFiles = getEnvCaseInsensitive(env, "ProgramFiles") || "C:\\Program Files";
  const programData = getEnvCaseInsensitive(env, "ProgramData") || "C:\\ProgramData";
  const candidates = [
    pWin.join("C:\\", "ffmpeg", "bin", exeName),
    pWin.join(programFiles, "ffmpeg", "bin", exeName),
    pWin.join(programData, "chocolatey", "bin", exeName)
  ];
  if (localAppData) {
    candidates.push(pWin.join(localAppData, "Microsoft", "WinGet", "Links", exeName));
  }
  if (userProfile) {
    candidates.push(pWin.join(userProfile, "scoop", "shims", exeName));
  }
  return candidates.filter((c) => fileExists(c));
}
async function detectSingleFfmpegTool(tool, options, siblingBaseCommand) {
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;
  const execRunner = options.execRunner ?? defaultExecRunner;
  const fileExists = options.fileExists ?? fs.existsSync;
  const pApi = platform === "win32" ? path.win32 : path.posix;
  const savedConfig = options.configPath ? loadRuntimePathsConfig(options.configPath) : {};
  const configuredRaw = (tool === "ffmpeg" ? options.configuredFfmpegPath || savedConfig.ffmpegPath || getEnvCaseInsensitive(env, "FFMPEG_PATH") : options.configuredFfprobePath || savedConfig.ffprobePath || getEnvCaseInsensitive(env, "FFPROBE_PATH")).trim();
  const candidates = [];
  const seen = /* @__PURE__ */ new Set();
  const add = (command, source, label) => {
    if (!seen.has(command)) {
      seen.add(command);
      candidates.push({ command, source, label });
    }
  };
  if (configuredRaw) {
    add(configuredRaw, "configured", `${configuredRaw} (configured)`);
  }
  if (siblingBaseCommand && (siblingBaseCommand.includes("/") || siblingBaseCommand.includes("\\"))) {
    const siblingName = platform === "win32" ? `${tool}.exe` : tool;
    const siblingPath = pApi.join(pApi.dirname(siblingBaseCommand), siblingName);
    if (fileExists(siblingPath)) {
      add(siblingPath, "sibling", `${siblingPath} (sibling)`);
    }
  }
  add(tool, "path", tool);
  if (platform === "win32") {
    for (const winPath of buildWindowsToolFallbackPaths(tool, env, fileExists)) {
      add(winPath, "os_fallback", winPath);
    }
  } else {
    for (const posixPath of [`/usr/bin/${tool}`, `/usr/local/bin/${tool}`, `/opt/homebrew/bin/${tool}`]) {
      if (fileExists(posixPath)) {
        add(posixPath, "os_fallback", posixPath);
      }
    }
  }
  const attempts = [];
  const versionRe = new RegExp(`${tool}\\s+version\\s+([^\\s]+)`, "i");
  for (const cand of candidates) {
    try {
      const res = await execRunner(cand.command, ["-version"], {
        cwd: options.rootDir,
        env,
        timeout: 5e3,
        windowsHide: true
      });
      const firstLine = res.stdout.trim().split(/\r?\n/)[0] || "";
      const match = firstLine.match(versionRe);
      if (!match) {
        attempts.push({
          label: cand.label,
          command: cand.command,
          source: cand.source,
          ok: false,
          reason: `Unexpected '${tool} -version' output: ${firstLine || res.stderr.trim() || "(empty)"}`
        });
        continue;
      }
      attempts.push({
        label: cand.label,
        command: cand.command,
        source: cand.source,
        ok: true,
        version: match[1],
        executablePath: cand.command
      });
      return {
        tool,
        ok: true,
        command: cand.command,
        executablePath: cand.command,
        version: match[1],
        source: cand.source,
        attempts
      };
    } catch (err) {
      const e = err;
      attempts.push({
        label: cand.label,
        command: cand.command,
        source: cand.source,
        ok: false,
        reason: [e.stderr, e.message].filter(Boolean).join(" ").trim() || `Failed to execute ${tool}`
      });
    }
  }
  const configInstructions = platform === "win32" ? [
    `1. Install FFmpeg (which includes ${tool}.exe) \u2014 e.g. via "winget install Gyan.FFmpeg" or extract from https://www.gyan.dev/ffmpeg/builds/ into C:\\ffmpeg\\bin.`,
    `2. Add C:\\ffmpeg\\bin to your Windows PATH, or set the exact path to ${tool}.exe in Runtime Environment Settings.`
  ] : [
    `1. Install ${tool} and ensure it is on PATH, or configure ${tool.toUpperCase()}_PATH.`
  ];
  return {
    tool,
    ok: false,
    error: `${tool} executable was not found or failed to run.
${configInstructions.join("\n")}`,
    configInstructions,
    attempts
  };
}
async function detectFfmpegTools(options = {}) {
  const ffmpeg = await detectSingleFfmpegTool("ffmpeg", options);
  const ffprobe = await detectSingleFfmpegTool(
    "ffprobe",
    options,
    ffmpeg.ok ? ffmpeg.executablePath : void 0
  );
  const ok = ffmpeg.ok && ffprobe.ok;
  const errors = [ffmpeg.error, ffprobe.error].filter(Boolean);
  return {
    ok,
    ffmpeg,
    ffprobe,
    error: errors.length > 0 ? errors.join("\n\n") : void 0
  };
}
async function inspectRuntimeEnvironment(options = {}) {
  const platform = options.platform ?? process.platform;
  const config = options.configPath ? loadRuntimePathsConfig(options.configPath) : {};
  const [python, tools] = await Promise.all([
    resolvePythonRuntime(options),
    detectFfmpegTools(options)
  ]);
  return {
    ok: python.ok && tools.ok,
    platform,
    python,
    ffmpeg: tools.ffmpeg,
    ffprobe: tools.ffprobe,
    config,
    checkedAt: (/* @__PURE__ */ new Date()).toISOString()
  };
}
function buildChildProcessEnv(baseEnv, tools, platform = process.platform) {
  const nextEnv = { ...baseEnv };
  const pApi = platform === "win32" ? path.win32 : path.posix;
  const delim = platform === "win32" ? ";" : ":";
  const extraDirs = [];
  for (const status of [tools.ffmpeg, tools.ffprobe]) {
    if (status.ok && status.executablePath && (status.executablePath.includes("/") || status.executablePath.includes("\\"))) {
      const dir = pApi.dirname(status.executablePath);
      if (dir && !extraDirs.includes(dir)) {
        extraDirs.push(dir);
      }
    }
  }
  if (extraDirs.length > 0) {
    const pathKey = Object.keys(nextEnv).find((k) => k.toLowerCase() === "path") || "PATH";
    const currentPath = nextEnv[pathKey] || "";
    nextEnv[pathKey] = currentPath ? `${extraDirs.join(delim)}${delim}${currentPath}` : extraDirs.join(delim);
  }
  nextEnv.PYTHONUTF8 = "1";
  nextEnv.PYTHONIOENCODING = "utf-8";
  return nextEnv;
}
var URI_SCHEME_RE = /^[a-zA-Z][a-zA-Z0-9+.-]{1,}:/;
var WINDOWS_DRIVE_ABS_RE = /^[a-zA-Z]:[\\/]/;
var WINDOWS_INVALID_BODY_CHARS_RE = /[<>"|?*]/;
var WINDOWS_BLOCKED_PREFIXES_RE = /^([a-zA-Z]:)?[\\/](Windows|System Volume Information|\$Recycle\.Bin)([\\/]|$)/i;
var POSIX_BLOCKED_PREFIXES_RE = /^\/(etc|proc|sys|dev|boot|sbin|usr\/sbin)(\/|$)/;
function isAbsoluteForPlatform(raw, platform) {
  if (platform === "win32") {
    return WINDOWS_DRIVE_ABS_RE.test(raw) || raw.startsWith("\\\\");
  }
  return path.posix.isAbsolute(raw);
}
function resolveLocalUserPath(rawInput, expectedKind, options) {
  const cleaned = String(rawInput ?? "").trim();
  const label = expectedKind === "file" ? "Media path" : "Directory path";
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
  const platform = options.platform ?? process.platform;
  const pApi = platform === "win32" ? path.win32 : path.posix;
  const normalizedRoot = pApi.resolve(options.rootDir);
  const existsFn = options.existsFn ?? fs.existsSync;
  const statFn = options.statFn ?? fs.statSync;
  let resolved;
  if (isAbsoluteForPlatform(cleaned, platform)) {
    if (platform === "win32" && !WINDOWS_DRIVE_ABS_RE.test(cleaned) && !cleaned.startsWith("\\\\")) {
      throw new Error(`${label} must specify a drive letter (e.g. C:\\, D:\\, E:\\) or valid absolute path: ${rawInput}`);
    }
    const body = WINDOWS_DRIVE_ABS_RE.test(cleaned) ? cleaned.slice(2) : cleaned;
    if (platform === "win32" && WINDOWS_INVALID_BODY_CHARS_RE.test(body)) {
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
  const checkProtected = (target) => {
    if (platform === "win32") {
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
      throw new Error(`${expectedKind === "file" ? "Media file" : "Directory"} not found: ${resolved}`);
    }
    const st = statFn(resolved);
    if (expectedKind === "file" && !st.isFile()) {
      throw new Error(`Expected a regular file, got non-file path: ${resolved}`);
    }
    if (expectedKind === "dir" && !st.isDirectory()) {
      throw new Error(`Expected a directory, got non-directory path: ${resolved}`);
    }
    if (!options.statFn && !options.existsFn) {
      try {
        checkProtected(fs.realpathSync(resolved));
      } catch (err) {
        if (err instanceof Error && err.message.startsWith("Access to protected")) {
          throw err;
        }
      }
    }
  }
  return resolved;
}

// electron/desktopStore.ts
import path2 from "node:path";
var URI_SCHEME_RE2 = /^[a-zA-Z][a-zA-Z0-9+.-]{1,}:/;
var WINDOWS_DRIVE_ABS_RE2 = /^[a-zA-Z]:[\\/]/;
var WINDOWS_INVALID_BODY_CHARS_RE2 = /[<>"|?*]/;
var WINDOWS_BLOCKED_PREFIXES_RE2 = /^([a-zA-Z]:)?[\\/](Windows|System Volume Information|\$Recycle\.Bin)([\\/]|$)/i;
var POSIX_BLOCKED_PREFIXES_RE2 = /^\/(etc|proc|sys|dev|boot|sbin|usr\/sbin)(\/|$)/;
function cleanPathString(rawInput, label) {
  const cleaned = String(rawInput ?? "").trim();
  if (!cleaned) {
    throw new Error(`${label} cannot be empty.`);
  }
  if (/[\0\x01-\x1f]/.test(cleaned)) {
    throw new Error(`${label} contains invalid control characters.`);
  }
  if (URI_SCHEME_RE2.test(cleaned)) {
    throw new Error(`${label} must be a local filesystem path, not a URI: ${rawInput}`);
  }
  if (cleaned.startsWith("\\\\.\\") || cleaned.startsWith("\\\\?\\")) {
    throw new Error(`${label} cannot target Windows device namespaces: ${rawInput}`);
  }
  return cleaned;
}
function assertValidPlatformPath(cleaned, label, platform) {
  const pApi = platform === "win32" ? path2.win32 : path2.posix;
  if (platform === "win32") {
    if (!WINDOWS_DRIVE_ABS_RE2.test(cleaned) && !cleaned.startsWith("\\\\")) {
      throw new Error(`${label} must be an absolute local path (e.g. C:\\, D:\\, E:\\): ${cleaned}`);
    }
    const body = WINDOWS_DRIVE_ABS_RE2.test(cleaned) ? cleaned.slice(2) : cleaned;
    if (WINDOWS_INVALID_BODY_CHARS_RE2.test(body)) {
      throw new Error(`${label} contains invalid Windows path characters: ${cleaned}`);
    }
    const resolved2 = pApi.resolve(cleaned);
    if (WINDOWS_BLOCKED_PREFIXES_RE2.test(resolved2)) {
      throw new Error(`Access to protected Windows system directory is not allowed: ${cleaned}`);
    }
    return resolved2;
  }
  if (!pApi.isAbsolute(cleaned)) {
    throw new Error(`${label} must be an absolute path: ${cleaned}`);
  }
  if (WINDOWS_INVALID_BODY_CHARS_RE2.test(cleaned)) {
    throw new Error(`${label} contains invalid filename characters: ${cleaned}`);
  }
  const resolved = pApi.resolve(cleaned);
  if (POSIX_BLOCKED_PREFIXES_RE2.test(resolved)) {
    throw new Error(`Access to protected system path is not allowed: ${cleaned}`);
  }
  return resolved;
}
function validateSaveXmlTarget(rawPath, platform = process.platform) {
  const cleaned = cleanPathString(rawPath, "XML output path");
  const withExt = /\.xml$/i.test(cleaned) ? cleaned : `${cleaned}.xml`;
  return assertValidPlatformPath(withExt, "XML output path", platform);
}

// server.ts
var execFileAsync = promisify2(execFile2);
var DEFAULT_ROOT_DIR = path3.resolve(process.env.THREADS_APP_ROOT || process.cwd());
var DEFAULT_RUNTIME_CONFIG_PATH = process.env.THREADS_RUNTIME_CONFIG_PATH ? path3.resolve(process.env.THREADS_RUNTIME_CONFIG_PATH) : path3.join(DEFAULT_ROOT_DIR, "runtime_config.json");
var PREVIEWABLE_MEDIA_EXTENSIONS = /* @__PURE__ */ new Set([
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".bmp",
  ".tif",
  ".tiff",
  ".mp3",
  ".wav",
  ".m4a",
  ".aac",
  ".flac",
  ".ogg",
  ".mp4",
  ".mov",
  ".mkv",
  ".m4v",
  ".avi",
  ".webm"
]);
function decodeFileUrlToDiskPath(pathurl) {
  if (!pathurl || !pathurl.startsWith("file://")) return void 0;
  try {
    const parsed = new URL(pathurl);
    let pathname = decodeURIComponent(parsed.pathname || "");
    if (/^\/[A-Za-z]:\//.test(pathname)) {
      pathname = pathname.slice(1).replace(/\//g, "\\");
    }
    return pathname || void 0;
  } catch {
    return void 0;
  }
}
function readTextTag(block, tag) {
  const m = block.match(new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`));
  return m ? m[1].trim() : "";
}
function readIntTag(block, tag, fallback = 0) {
  const val = Number.parseInt(readTextTag(block, tag), 10);
  return Number.isFinite(val) ? val : fallback;
}
function extractTopLevelBlocks(xml, tag) {
  const results = [];
  const openTagRe = new RegExp(`<${tag}(?:\\s[^>]*)?>`, "g");
  const closeTag = `</${tag}>`;
  let match;
  let searchFrom = 0;
  while (searchFrom < xml.length) {
    openTagRe.lastIndex = searchFrom;
    match = openTagRe.exec(xml);
    if (!match) break;
    const startIdx = match.index;
    let depth = 1;
    let cursor = startIdx + match[0].length;
    const nestedOpenRe = new RegExp(`<${tag}(?:\\s[^>]*)?>|</${tag}>`, "g");
    nestedOpenRe.lastIndex = cursor;
    let innerMatch;
    while ((innerMatch = nestedOpenRe.exec(xml)) !== null) {
      if (innerMatch[0].startsWith("</")) {
        depth -= 1;
        if (depth === 0) {
          const endIdx = innerMatch.index + closeTag.length;
          results.push(xml.slice(startIdx, endIdx));
          searchFrom = endIdx;
          break;
        }
      } else if (!innerMatch[0].endsWith("/>")) {
        depth += 1;
      }
    }
    if (depth !== 0) break;
  }
  return results;
}
function parseXmemlSummary(xml) {
  const seqBlock = extractTopLevelBlocks(xml, "sequence")[0] || xml;
  const mediaBlock = extractTopLevelBlocks(seqBlock, "media")[0] || "";
  const videoBlock = extractTopLevelBlocks(mediaBlock, "video")[0] || "";
  const audioBlock = extractTopLevelBlocks(mediaBlock, "audio")[0] || "";
  const seqName = readTextTag(seqBlock, "name") || "Threads_Timeline";
  const seqDuration = readIntTag(seqBlock, "duration", 0);
  const seqRateBlock = extractTopLevelBlocks(seqBlock, "rate")[0] || "";
  const timebase = readIntTag(seqRateBlock, "timebase", 30);
  const ntsc = readTextTag(seqRateBlock, "ntsc").toUpperCase() === "TRUE";
  const vFormat = extractTopLevelBlocks(videoBlock, "format")[0] || "";
  const width = readIntTag(vFormat, "width", 1080);
  const height = readIntTag(vFormat, "height", 1920);
  const aFormat = extractTopLevelBlocks(audioBlock, "format")[0] || "";
  const sampleRate = readIntTag(aFormat, "samplerate", 48e3);
  const audioDepth = readIntTag(aFormat, "depth", 16);
  const channelCount = readIntTag(audioBlock, "channelcount", 2);
  const filePathMap = /* @__PURE__ */ new Map();
  const fileBlocks = extractTopLevelBlocks(seqBlock, "file");
  for (const fb of fileBlocks) {
    const idMatch = fb.match(/<file\s+[^>]*id="([^"]+)"/);
    if (!idMatch) continue;
    const fid = idMatch[1];
    const pu = readTextTag(fb, "pathurl");
    if (pu && !filePathMap.has(fid)) {
      filePathMap.set(fid, pu);
    }
  }
  const parseTracks = (sectionBlock, mediaKind) => {
    const trackBlocks = extractTopLevelBlocks(sectionBlock, "track");
    return trackBlocks.map((tb, idx) => {
      const trackIndex = idx + 1;
      const clipBlocks = extractTopLevelBlocks(tb, "clipitem");
      const clips = clipBlocks.map((cb) => {
        const idMatch = cb.match(/<clipitem\s+[^>]*id="([^"]+)"/);
        const fileMatch = cb.match(/<file\s+[^>]*id="([^"]+)"/);
        const fileId = fileMatch ? fileMatch[1] : "";
        const linkBlocks = extractTopLevelBlocks(cb, "link");
        const links = linkBlocks.map((lb) => ({
          linkclipref: readTextTag(lb, "linkclipref"),
          mediatype: readTextTag(lb, "mediatype"),
          trackindex: readIntTag(lb, "trackindex", 0),
          clipindex: readIntTag(lb, "clipindex", 0)
        }));
        const resolvedPathUrl = filePathMap.get(fileId) || "";
        return {
          id: idMatch ? idMatch[1] : "",
          name: readTextTag(cb, "name"),
          start: readIntTag(cb, "start", 0),
          end: readIntTag(cb, "end", 0),
          inFrame: readIntTag(cb, "in", 0),
          outFrame: readIntTag(cb, "out", 0),
          duration: readIntTag(cb, "duration", 0),
          isStill: readTextTag(cb, "stillframe").toUpperCase() === "TRUE",
          fileId,
          pathurl: resolvedPathUrl,
          diskPath: decodeFileUrlToDiskPath(resolvedPathUrl),
          mediaKind,
          trackIndex,
          links
        };
      });
      return { index: trackIndex, mediaKind, clips };
    });
  };
  return {
    name: seqName,
    duration: seqDuration,
    timebase,
    ntsc,
    width,
    height,
    sampleRate,
    audioDepth,
    channelCount,
    videoTracks: parseTracks(videoBlock, "video"),
    audioTracks: parseTracks(audioBlock, "audio"),
    uniqueFilesCount: filePathMap.size
  };
}
async function createApp(options = {}) {
  const ROOT_DIR = path3.resolve(options.rootDir || DEFAULT_ROOT_DIR);
  const TEST_ASSETS_DIR = path3.join(ROOT_DIR, "test_assets");
  const SETTINGS_PATH = path3.join(ROOT_DIR, "settings.json");
  const MANIFEST_PATH = path3.join(ROOT_DIR, "test_manifest.json");
  const SAMPLE_XML_PATH = path3.join(ROOT_DIR, "Threads_Timeline_Sample.xml");
  const FFPROBE_LOG_PATH = path3.join(ROOT_DIR, "FFPROBE_MEME_LOG.json");
  const PROTOTYPE_PY = path3.join(ROOT_DIR, "prototype.py");
  const WORKFLOW_SCANNER_PY = path3.join(ROOT_DIR, "workflow_scanner.py");
  const DTD_PATH = path3.join(ROOT_DIR, "xmeml_v5.dtd");
  const RUNTIME_CONFIG_PATH = path3.resolve(options.runtimeConfigPath || DEFAULT_RUNTIME_CONFIG_PATH);
  const DEFAULT_EXPORTS_DIR = path3.join(
    process.env.THREADS_USER_DATA_DIR ? path3.resolve(process.env.THREADS_USER_DATA_DIR) : ROOT_DIR,
    "exports"
  );
  let latestGeneratedXml = null;
  let latestGeneratedName = "Threads_Timeline_Sample.xml";
  let latestGeneratedOutputPath = null;
  function resolveWorkspaceMediaPath(rawPath) {
    return resolveLocalUserPath(rawPath, "file", {
      rootDir: ROOT_DIR,
      mustExist: true
    });
  }
  function resolveWorkspaceDirPath(rawPath, mustExist = true) {
    return resolveLocalUserPath(rawPath, "dir", {
      rootDir: ROOT_DIR,
      mustExist
    });
  }
  async function runPythonArgs(args, runOpts = {}) {
    const python = await resolvePythonRuntime({
      rootDir: ROOT_DIR,
      configPath: RUNTIME_CONFIG_PATH
    });
    if (!python.ok || !python.command) {
      throw new EnvironmentDependencyError(
        python.error || "Python 3.10+ runtime is not available.",
        503
      );
    }
    let childEnv = {
      ...process.env,
      PYTHONUTF8: "1",
      PYTHONIOENCODING: "utf-8"
    };
    const tools = await detectFfmpegTools({
      rootDir: ROOT_DIR,
      configPath: RUNTIME_CONFIG_PATH
    });
    if (runOpts.requireFfmpeg && !tools.ok) {
      throw new EnvironmentDependencyError(
        tools.error || "FFmpeg / FFprobe executable is missing or cannot execute.",
        503
      );
    }
    if (tools.ok || tools.ffmpeg.ok || tools.ffprobe.ok) {
      childEnv = buildChildProcessEnv(childEnv, tools);
    }
    try {
      const res = await execFileAsync(python.command, [...python.prefixArgs, ...args], {
        cwd: ROOT_DIR,
        env: childEnv,
        maxBuffer: 10 * 1024 * 1024,
        timeout: runOpts.timeoutMs ?? 12e4,
        windowsHide: true
      });
      return { stdout: res.stdout, stderr: res.stderr };
    } catch (err) {
      const e = err;
      throw new Error(
        [e.stderr, e.stdout, e.message].filter(Boolean).join("\n").trim() || "Python execution failed"
      );
    }
  }
  async function runPrototype(args, runOpts = {}) {
    return runPythonArgs([PROTOTYPE_PY, ...args], runOpts);
  }
  async function runWorkflowScanner(args, runOpts = {}) {
    return runPythonArgs([WORKFLOW_SCANNER_PY, ...args], runOpts);
  }
  function resolveAndSanitizeSettings(rawSettings, strictOptionalFolders = true) {
    const resolvedSettings = JSON.parse(JSON.stringify(rawSettings));
    if (resolvedSettings.timeline?.default_pop_audio) {
      resolvedSettings.timeline.default_pop_audio = resolveWorkspaceMediaPath(
        String(resolvedSettings.timeline.default_pop_audio)
      );
    }
    if (resolvedSettings.background?.enabled) {
      if (resolvedSettings.background.folder) {
        try {
          resolvedSettings.background.folder = resolveWorkspaceDirPath(
            String(resolvedSettings.background.folder),
            true
          );
        } catch (err) {
          if (strictOptionalFolders) throw err;
          resolvedSettings.background.enabled = false;
        }
      } else if (!strictOptionalFolders) {
        resolvedSettings.background.enabled = false;
      }
    }
    if (resolvedSettings.music?.enabled) {
      if (resolvedSettings.music.library_folder) {
        try {
          resolvedSettings.music.library_folder = resolveWorkspaceDirPath(
            String(resolvedSettings.music.library_folder),
            true
          );
        } catch (err) {
          if (strictOptionalFolders) throw err;
          resolvedSettings.music.enabled = false;
        }
      } else if (!strictOptionalFolders) {
        resolvedSettings.music.enabled = false;
      }
    }
    return resolvedSettings;
  }
  function resolveAndSanitizeManifest(rawManifest, resolvedSettings, requirePop = true) {
    if (!Array.isArray(rawManifest.items) || rawManifest.items.length === 0) {
      throw new Error("Timeline requires at least one item.");
    }
    const effectivePopPath = rawManifest.pop_audio ? resolveWorkspaceMediaPath(String(rawManifest.pop_audio)) : resolvedSettings.timeline?.default_pop_audio;
    if (requirePop && rawManifest.items.length > 1 && !effectivePopPath) {
      throw new Error("pop_audio is required when timeline has 2 or more items.");
    }
    return {
      pop_audio: effectivePopPath || null,
      items: rawManifest.items.map((item, idx) => ({
        id: String(item.id || `item_${String(idx + 1).padStart(2, "0")}`),
        description: String(item.description || ""),
        image: resolveWorkspaceMediaPath(String(item.image || "")),
        voiceover: resolveWorkspaceMediaPath(String(item.voiceover || "")),
        meme: item.meme_enabled && item.meme ? resolveWorkspaceMediaPath(String(item.meme)) : null,
        meme_enabled: Boolean(item.meme_enabled),
        meme_duration_seconds: Number(item.meme_duration_seconds || 0),
        meme_audio_enabled: item.meme_audio_enabled !== false
      }))
    };
  }
  const app = express();
  app.use(express.json({ limit: "4mb" }));
  let boundHost = options.host || process.env.HOST || "127.0.0.1";
  let boundPort = options.port ?? (process.env.PORT !== void 0 ? Number(process.env.PORT) : 3e3);
  app.get("/api/health", (_req, res) => {
    res.json({
      ok: true,
      pid: process.pid,
      host: boundHost,
      port: boundPort
    });
  });
  app.get("/api/environment", async (_req, res) => {
    try {
      const envStatus = await inspectRuntimeEnvironment({
        rootDir: ROOT_DIR,
        configPath: RUNTIME_CONFIG_PATH
      });
      res.json(envStatus);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to inspect runtime environment";
      res.status(500).json({ ok: false, error: msg });
    }
  });
  app.post("/api/environment/config", async (req, res) => {
    try {
      const body = req.body || {};
      const existing = loadRuntimePathsConfig(RUNTIME_CONFIG_PATH);
      const nextConfig = {
        pythonPath: body.pythonPath !== void 0 ? String(body.pythonPath) : existing.pythonPath,
        ffmpegPath: body.ffmpegPath !== void 0 ? String(body.ffmpegPath) : existing.ffmpegPath,
        ffprobePath: body.ffprobePath !== void 0 ? String(body.ffprobePath) : existing.ffprobePath
      };
      saveRuntimePathsConfig(RUNTIME_CONFIG_PATH, nextConfig);
      const envStatus = await inspectRuntimeEnvironment({
        rootDir: ROOT_DIR,
        configPath: RUNTIME_CONFIG_PATH
      });
      res.json(envStatus);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to update runtime configuration";
      res.status(400).json({ ok: false, error: msg });
    }
  });
  app.get("/api/state", async (_req, res) => {
    try {
      const settings = JSON.parse(fs2.readFileSync(SETTINGS_PATH, "utf-8"));
      const manifest = JSON.parse(fs2.readFileSync(MANIFEST_PATH, "utf-8"));
      const sampleXml = fs2.existsSync(SAMPLE_XML_PATH) ? fs2.readFileSync(SAMPLE_XML_PATH, "utf-8") : "";
      const ffprobeLog = fs2.existsSync(FFPROBE_LOG_PATH) ? JSON.parse(fs2.readFileSync(FFPROBE_LOG_PATH, "utf-8")) : [];
      const assets = fs2.existsSync(TEST_ASSETS_DIR) ? fs2.readdirSync(TEST_ASSETS_DIR).sort() : [];
      const environment = await inspectRuntimeEnvironment({
        rootDir: ROOT_DIR,
        configPath: RUNTIME_CONFIG_PATH
      });
      const activeXml = latestGeneratedXml ?? sampleXml;
      const summary = activeXml ? parseXmemlSummary(activeXml) : null;
      res.json({
        settings,
        manifest,
        xml: activeXml,
        xmlName: latestGeneratedName,
        outputPath: latestGeneratedOutputPath,
        defaultExportDir: DEFAULT_EXPORTS_DIR,
        summary,
        ffprobeLog,
        assets,
        environment
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load workspace state";
      res.status(500).json({ error: msg });
    }
  });
  app.post("/api/threads/scan", async (req, res) => {
    const tmpDir = fs2.mkdtempSync(path3.join(os.tmpdir(), "xmeml-threads-"));
    try {
      const body = req.body || {};
      const resolvedFolder = resolveWorkspaceDirPath(String(body.folder || ""), true);
      const baseSettings = JSON.parse(fs2.readFileSync(SETTINGS_PATH, "utf-8"));
      if (body.sequence?.fps_numerator && body.sequence?.fps_denominator) {
        baseSettings.sequence.fps_numerator = Number(body.sequence.fps_numerator);
        baseSettings.sequence.fps_denominator = Number(body.sequence.fps_denominator);
      }
      const tmpSettings = path3.join(tmpDir, "settings.json");
      fs2.writeFileSync(tmpSettings, JSON.stringify(baseSettings, null, 2), "utf-8");
      const out = await runWorkflowScanner(
        ["--scan-threads", resolvedFolder, "--settings", tmpSettings],
        { requireFfmpeg: true, timeoutMs: 12e4 }
      );
      res.json(JSON.parse(out.stdout));
    } catch (err) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : "Failed to scan Threads folder";
      res.status(status).json({
        exists: false,
        endpoint: "POST /api/threads/scan",
        error: msg
      });
    } finally {
      fs2.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
  app.post("/api/background/scan", async (req, res) => {
    const tmpDir = fs2.mkdtempSync(path3.join(os.tmpdir(), "xmeml-bg-"));
    try {
      const body = req.body || {};
      const resolvedFolder = resolveWorkspaceDirPath(String(body.folder || ""), true);
      const settingsObj = body.settings ? JSON.parse(JSON.stringify(body.settings)) : JSON.parse(fs2.readFileSync(SETTINGS_PATH, "utf-8"));
      const tmpSettings = path3.join(tmpDir, "settings.json");
      fs2.writeFileSync(tmpSettings, JSON.stringify(settingsObj, null, 2), "utf-8");
      const args = ["--scan-background", resolvedFolder, "--settings", tmpSettings];
      if (typeof body.requiredFrames === "number" && body.requiredFrames > 0) {
        args.push("--required-frames", String(Math.round(body.requiredFrames)));
      }
      if (typeof body.handleSeconds === "number" && body.handleSeconds >= 0) {
        args.push("--handle-seconds", String(body.handleSeconds));
      }
      const out = await runWorkflowScanner(args, { requireFfmpeg: true, timeoutMs: 12e4 });
      res.json(JSON.parse(out.stdout));
    } catch (err) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : "Failed to scan Background folder";
      res.status(status).json({
        exists: false,
        endpoint: "POST /api/background/scan",
        error: msg
      });
    } finally {
      fs2.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
  app.post("/api/plan/preview", async (req, res) => {
    const tmpDir = fs2.mkdtempSync(path3.join(os.tmpdir(), "xmeml-plan-"));
    try {
      const body = req.body || {};
      const rawSettings = body.settings ?? JSON.parse(fs2.readFileSync(SETTINGS_PATH, "utf-8"));
      const resolvedSettings = resolveAndSanitizeSettings(rawSettings, false);
      const rawManifest = body.manifest ?? JSON.parse(fs2.readFileSync(MANIFEST_PATH, "utf-8"));
      const resolvedManifest = resolveAndSanitizeManifest(rawManifest, resolvedSettings, true);
      const urlHost = typeof body.urlHost === "string" ? body.urlHost : "localhost";
      const tmpSettings = path3.join(tmpDir, "settings.json");
      const tmpManifest = path3.join(tmpDir, "manifest.json");
      fs2.writeFileSync(tmpSettings, JSON.stringify(resolvedSettings, null, 2), "utf-8");
      fs2.writeFileSync(tmpManifest, JSON.stringify(resolvedManifest, null, 2), "utf-8");
      const out = await runWorkflowScanner(
        [
          "--preview-plan",
          "--manifest",
          tmpManifest,
          "--settings",
          tmpSettings,
          "--url-host",
          urlHost
        ],
        { requireFfmpeg: true, timeoutMs: 12e4 }
      );
      res.json(JSON.parse(out.stdout));
    } catch (err) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : "Failed to preview timeline plan";
      res.status(status).json({
        ok: false,
        endpoint: "POST /api/plan/preview",
        error: msg
      });
    } finally {
      fs2.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
  app.get("/api/music/scan", async (req, res) => {
    const tmpDir = fs2.mkdtempSync(path3.join(os.tmpdir(), "xmeml-music-"));
    try {
      const settingsObj = JSON.parse(fs2.readFileSync(SETTINGS_PATH, "utf-8"));
      const rawDir = String(
        req.query.libraryDir ?? settingsObj.music?.library_folder ?? "Music_Library"
      ).trim();
      const resolvedDir = resolveWorkspaceDirPath(rawDir, false);
      if (!fs2.existsSync(resolvedDir) || !fs2.statSync(resolvedDir).isDirectory()) {
        res.json({
          exists: false,
          library_root: resolvedDir,
          categories: [],
          scanned: []
        });
        return;
      }
      const fpsNum = Number.parseInt(String(req.query.fpsNum ?? ""), 10);
      const fpsDen = Number.parseInt(String(req.query.fpsDen ?? ""), 10);
      let effectiveSettingsPath = SETTINGS_PATH;
      if (Number.isFinite(fpsNum) && fpsNum > 0 && Number.isFinite(fpsDen) && fpsDen > 0) {
        const tmpSettingsObj = JSON.parse(JSON.stringify(settingsObj));
        tmpSettingsObj.sequence.fps_numerator = fpsNum;
        tmpSettingsObj.sequence.fps_denominator = fpsDen;
        effectiveSettingsPath = path3.join(tmpDir, "settings.json");
        fs2.writeFileSync(effectiveSettingsPath, JSON.stringify(tmpSettingsObj, null, 2), "utf-8");
      }
      const args = ["--music-scan", resolvedDir, "--settings", effectiveSettingsPath];
      const category = String(req.query.category ?? "").trim();
      if (category) {
        args.push("--music-category", category);
      }
      const reqFrames = Number.parseInt(String(req.query.requiredFrames ?? ""), 10);
      if (Number.isFinite(reqFrames) && reqFrames > 0) {
        args.push("--music-required-frames", String(reqFrames));
      }
      const scanOut = await runPrototype(args, { requireFfmpeg: true });
      const parsed = JSON.parse(scanOut.stdout);
      res.json({ exists: true, ...parsed });
    } catch (err) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : "Music Library scan failed";
      res.status(status).json({
        exists: false,
        endpoint: "GET /api/music/scan",
        error: msg
      });
    } finally {
      fs2.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
  app.post("/api/generate", async (req, res) => {
    const tmpDir = fs2.mkdtempSync(path3.join(os.tmpdir(), "xmeml-gen-"));
    try {
      const body = req.body || {};
      const settingsObj = body.settings ?? JSON.parse(fs2.readFileSync(SETTINGS_PATH, "utf-8"));
      const resolvedSettings = resolveAndSanitizeSettings(settingsObj);
      const rawManifest = body.manifest ?? JSON.parse(fs2.readFileSync(MANIFEST_PATH, "utf-8"));
      const memeAudioMode = body.memeAudioMode === "embedded" ? "embedded" : "wav_fallback";
      const urlHost = typeof body.urlHost === "string" ? body.urlHost : "localhost";
      const resolvedManifest = resolveAndSanitizeManifest(rawManifest, resolvedSettings, true);
      let persistentOutputXml;
      if (typeof body.outputPath === "string" && body.outputPath.trim()) {
        const cleaned = body.outputPath.trim();
        const absCandidate = path3.isAbsolute(cleaned) ? cleaned : path3.resolve(ROOT_DIR, cleaned);
        persistentOutputXml = validateSaveXmlTarget(absCandidate);
      } else if (typeof body.outputDir === "string" && body.outputDir.trim()) {
        const outDir = resolveWorkspaceDirPath(body.outputDir.trim(), false);
        fs2.mkdirSync(outDir, { recursive: true });
        persistentOutputXml = path3.join(outDir, "Threads_Timeline_Generated.xml");
      } else {
        fs2.mkdirSync(DEFAULT_EXPORTS_DIR, { recursive: true });
        persistentOutputXml = path3.join(DEFAULT_EXPORTS_DIR, "Threads_Timeline_Generated.xml");
      }
      fs2.mkdirSync(path3.dirname(persistentOutputXml), { recursive: true });
      const tmpSettingsPath = path3.join(tmpDir, "settings.json");
      const tmpManifestPath = path3.join(tmpDir, "manifest.json");
      const tmpFfprobeLog = path3.join(tmpDir, "ffprobe_log.json");
      fs2.writeFileSync(tmpSettingsPath, JSON.stringify(resolvedSettings, null, 2), "utf-8");
      fs2.writeFileSync(tmpManifestPath, JSON.stringify(resolvedManifest, null, 2), "utf-8");
      const exportOut = await runWorkflowScanner(
        [
          "--export-and-verify",
          "--manifest",
          tmpManifestPath,
          "--settings",
          tmpSettingsPath,
          "--output",
          persistentOutputXml,
          "--meme-audio-mode",
          memeAudioMode,
          "--url-host",
          urlHost,
          "--ffprobe-log",
          tmpFfprobeLog,
          "--dtd",
          DTD_PATH
        ],
        { requireFfmpeg: true, timeoutMs: 18e4 }
      );
      const exportData = JSON.parse(exportOut.stdout);
      const xmlContent = fs2.readFileSync(exportData.output_path, "utf-8");
      const ffprobeLog = fs2.existsSync(tmpFfprobeLog) ? JSON.parse(fs2.readFileSync(tmpFfprobeLog, "utf-8")) : [];
      latestGeneratedXml = xmlContent;
      latestGeneratedName = exportData.output_name;
      latestGeneratedOutputPath = exportData.output_path;
      res.json({
        ok: true,
        xml: xmlContent,
        xmlName: exportData.output_name,
        outputPath: exportData.output_path,
        derivedAudioDir: exportData.derived_audio_dir,
        derivedWavs: exportData.derived_wavs.map((w) => w.name),
        derivedWavFiles: exportData.derived_wavs,
        mediaCheck: exportData.media_check,
        summary: exportData.summary,
        ffprobeLog,
        reports: {
          generation: exportData.generation_report,
          validation: exportData.validation_report,
          mediaReport: exportData.media_report,
          memeAudioReport: exportData.meme_audio_report,
          backgroundReport: exportData.background_report ?? void 0,
          musicReport: exportData.music_report ?? void 0
        }
      });
    } catch (err) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : "XMEML generation failed";
      res.status(status).json({
        ok: false,
        endpoint: "POST /api/generate",
        error: msg
      });
    } finally {
      fs2.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
  app.post("/api/validate", async (req, res) => {
    const tmpDir = fs2.mkdtempSync(path3.join(os.tmpdir(), "xmeml-val-"));
    try {
      const body = req.body || {};
      const xml = String(body.xml || "");
      if (!xml.trim()) {
        res.status(400).json({ error: "XML content is required." });
        return;
      }
      const xmlPath = path3.join(tmpDir, "input.xml");
      fs2.writeFileSync(xmlPath, xml, "utf-8");
      const valOut = await runPrototype(["--validate", xmlPath, "--dtd", DTD_PATH]);
      const mediaOut = await runPrototype(["--media-report", xmlPath]);
      const memeOut = await runPrototype(["--meme-audio-report", xmlPath]);
      res.json({
        valid: true,
        validation: valOut.stdout.trim(),
        mediaReport: mediaOut.stdout.trim(),
        memeAudioReport: memeOut.stdout.trim(),
        summary: parseXmemlSummary(xml)
      });
    } catch (err) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : "Validation failed";
      res.status(status).json({ valid: false, error: msg });
    } finally {
      fs2.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
  app.post("/api/run-tests", async (_req, res) => {
    try {
      const result = await runPythonArgs(
        ["-m", "unittest", "test_timeline.py", "-v"],
        { requireFfmpeg: true, timeoutMs: 3e5 }
      );
      const output = [result.stdout, result.stderr].filter(Boolean).join("\n").trim();
      res.json({ ok: true, output });
    } catch (err) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 500;
      const e = err;
      const output = [e.stdout, e.stderr, e.message].filter(Boolean).join("\n").trim();
      res.status(status).json({ ok: false, output });
    }
  });
  app.get("/api/download-xml", (_req, res) => {
    const xml = latestGeneratedXml ?? (fs2.existsSync(SAMPLE_XML_PATH) ? fs2.readFileSync(SAMPLE_XML_PATH, "utf-8") : "");
    if (!xml) {
      res.status(404).json({ error: "No XML available" });
      return;
    }
    res.setHeader("Content-Type", "application/xml; charset=utf-8");
    res.setHeader("Content-Disposition", `attachment; filename="${latestGeneratedName}"`);
    res.send(xml);
  });
  app.get("/api/assets/:filename", (req, res) => {
    try {
      const rawName = decodeURIComponent(String(req.params.filename || ""));
      const resolved = path3.resolve(TEST_ASSETS_DIR, rawName);
      if (!resolved.startsWith(TEST_ASSETS_DIR + path3.sep)) {
        res.status(403).json({ error: "Forbidden" });
        return;
      }
      if (!fs2.existsSync(resolved) || !fs2.statSync(resolved).isFile()) {
        res.status(404).json({ error: "Asset not found" });
        return;
      }
      res.sendFile(resolved);
    } catch {
      res.status(400).json({ error: "Invalid asset name" });
    }
  });
  app.get("/api/media-preview", (req, res) => {
    try {
      const rawPath = String(req.query.path ?? "").trim();
      const resolved = resolveWorkspaceMediaPath(rawPath);
      const ext = path3.extname(resolved).toLowerCase();
      if (!PREVIEWABLE_MEDIA_EXTENSIONS.has(ext)) {
        res.status(403).json({ error: `Preview unsupported for file extension: ${ext || "(none)"}` });
        return;
      }
      res.sendFile(resolved);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Media file unavailable";
      res.status(400).json({ error: msg });
    }
  });
  const nodeEnv = options.nodeEnv ?? process.env.NODE_ENV ?? "development";
  let viteClose = null;
  if (nodeEnv !== "production") {
    const { createServer: createViteServer } = await import("vite");
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: "spa"
    });
    app.use(vite.middlewares);
    viteClose = () => vite.close();
  } else {
    const distDir = path3.join(ROOT_DIR, "dist");
    app.use(express.static(distDir));
    app.get("*", (_req, res) => {
      res.sendFile(path3.join(distDir, "index.html"));
    });
  }
  const server = http.createServer(app);
  await new Promise((resolve, reject) => {
    const onError = (err) => reject(err);
    server.once("error", onError);
    server.listen(boundPort, boundHost, () => {
      server.removeListener("error", onError);
      const addr = server.address();
      if (addr && typeof addr === "object") {
        boundHost = addr.address;
        boundPort = addr.port;
      }
      resolve();
    });
  });
  const url = `http://${boundHost}:${boundPort}`;
  console.log(`THREADS_BACKEND_READY ${JSON.stringify({ host: boundHost, port: boundPort, url })}`);
  console.log(`Threads Timeline Builder server running on ${url}`);
  let closed = false;
  const close = async () => {
    if (closed) return;
    closed = true;
    await new Promise((resolve) => {
      server.close(() => resolve());
      if (typeof server.closeAllConnections === "function") {
        server.closeAllConnections();
      }
    });
    if (viteClose) {
      await viteClose();
    }
  };
  return { app, server, host: boundHost, port: boundPort, url, close };
}
var EnvironmentDependencyError = class extends Error {
  constructor(message, statusCode = 503) {
    super(message);
    this.name = "EnvironmentDependencyError";
    this.statusCode = statusCode;
  }
};
var isMainModule = (() => {
  if (!process.argv[1]) return false;
  try {
    return path3.resolve(fileURLToPath(import.meta.url)) === path3.resolve(process.argv[1]);
  } catch {
    return false;
  }
})();
if (isMainModule) {
  createApp().then((instance) => {
    const shutdown = () => {
      void instance.close().finally(() => process.exit(0));
    };
    process.once("SIGINT", shutdown);
    process.once("SIGTERM", shutdown);
  }).catch((err) => {
    console.error("Failed to start Threads Timeline Builder backend:", err);
    process.exit(1);
  });
}
export {
  createApp
};
