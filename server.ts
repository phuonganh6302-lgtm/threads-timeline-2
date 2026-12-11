import express from 'express';
import type {Request, Response} from 'express';
import {execFile} from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {
  buildChildProcessEnv,
  detectFfmpegTools,
  inspectRuntimeEnvironment,
  loadRuntimePathsConfig,
  resolveLocalUserPath,
  resolvePythonRuntime,
  saveRuntimePathsConfig,
} from './runtimeEnv.ts';
import {validateSaveXmlTarget} from './electron/desktopStore.ts';

const execFileAsync = promisify(execFile);

const DEFAULT_ROOT_DIR = path.resolve(process.env.THREADS_APP_ROOT || process.cwd());
const DEFAULT_RUNTIME_CONFIG_PATH = process.env.THREADS_RUNTIME_CONFIG_PATH
  ? path.resolve(process.env.THREADS_RUNTIME_CONFIG_PATH)
  : path.join(DEFAULT_ROOT_DIR, 'runtime_config.json');

export interface CreateAppOptions {
  host?: string;
  port?: number;
  rootDir?: string;
  runtimeConfigPath?: string;
  nodeEnv?: string;
}

export interface ServerInstance {
  app: express.Express;
  server: http.Server;
  host: string;
  port: number;
  url: string;
  close: () => Promise<void>;
}

interface ParsedClipItem {
  id: string;
  name: string;
  start: number;
  end: number;
  inFrame: number;
  outFrame: number;
  duration: number;
  isStill: boolean;
  fileId: string;
  pathurl: string;
  mediaKind: 'video' | 'audio';
  trackIndex: number;
  diskPath?: string;
  links: Array<{
    linkclipref: string;
    mediatype: string;
    trackindex: number;
    clipindex: number;
  }>;
}

interface ParsedTrack {
  index: number;
  mediaKind: 'video' | 'audio';
  clips: ParsedClipItem[];
}

interface ParsedSequenceSummary {
  name: string;
  duration: number;
  timebase: number;
  ntsc: boolean;
  width: number;
  height: number;
  sampleRate: number;
  audioDepth: number;
  channelCount: number;
  videoTracks: ParsedTrack[];
  audioTracks: ParsedTrack[];
  uniqueFilesCount: number;
}

const PREVIEWABLE_MEDIA_EXTENSIONS = new Set([
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
  '.bmp',
  '.tif',
  '.tiff',
  '.mp3',
  '.wav',
  '.m4a',
  '.aac',
  '.flac',
  '.ogg',
  '.mp4',
  '.mov',
  '.mkv',
  '.m4v',
  '.avi',
  '.webm',
]);

function decodeFileUrlToDiskPath(pathurl: string): string | undefined {
  if (!pathurl || !pathurl.startsWith('file://')) return undefined;
  try {
    const parsed = new URL(pathurl);
    let pathname = decodeURIComponent(parsed.pathname || '');
    if (/^\/[A-Za-z]:\//.test(pathname)) {
      pathname = pathname.slice(1).replace(/\//g, '\\');
    }
    return pathname || undefined;
  } catch {
    return undefined;
  }
}

function readTextTag(block: string, tag: string): string {
  const m = block.match(new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`));
  return m ? m[1].trim() : '';
}

function readIntTag(block: string, tag: string, fallback = 0): number {
  const val = Number.parseInt(readTextTag(block, tag), 10);
  return Number.isFinite(val) ? val : fallback;
}

function extractTopLevelBlocks(xml: string, tag: string): string[] {
  const results: string[] = [];
  const openTagRe = new RegExp(`<${tag}(?:\\s[^>]*)?>`, 'g');
  const closeTag = `</${tag}>`;
  let match: RegExpExecArray | null;
  let searchFrom = 0;

  while (searchFrom < xml.length) {
    openTagRe.lastIndex = searchFrom;
    match = openTagRe.exec(xml);
    if (!match) break;

    const startIdx = match.index;
    let depth = 1;
    let cursor = startIdx + match[0].length;
    const nestedOpenRe = new RegExp(`<${tag}(?:\\s[^>]*)?>|</${tag}>`, 'g');
    nestedOpenRe.lastIndex = cursor;

    let innerMatch: RegExpExecArray | null;
    while ((innerMatch = nestedOpenRe.exec(xml)) !== null) {
      if (innerMatch[0].startsWith('</')) {
        depth -= 1;
        if (depth === 0) {
          const endIdx = innerMatch.index + closeTag.length;
          results.push(xml.slice(startIdx, endIdx));
          searchFrom = endIdx;
          break;
        }
      } else if (!innerMatch[0].endsWith('/>')) {
        depth += 1;
      }
    }
    if (depth !== 0) break;
  }
  return results;
}

function parseXmemlSummary(xml: string): ParsedSequenceSummary {
  const seqBlock = extractTopLevelBlocks(xml, 'sequence')[0] || xml;
  const mediaBlock = extractTopLevelBlocks(seqBlock, 'media')[0] || '';
  const videoBlock = extractTopLevelBlocks(mediaBlock, 'video')[0] || '';
  const audioBlock = extractTopLevelBlocks(mediaBlock, 'audio')[0] || '';

  const seqName = readTextTag(seqBlock, 'name') || 'Threads_Timeline';
  const seqDuration = readIntTag(seqBlock, 'duration', 0);
  const seqRateBlock = extractTopLevelBlocks(seqBlock, 'rate')[0] || '';
  const timebase = readIntTag(seqRateBlock, 'timebase', 30);
  const ntsc = readTextTag(seqRateBlock, 'ntsc').toUpperCase() === 'TRUE';

  const vFormat = extractTopLevelBlocks(videoBlock, 'format')[0] || '';
  const width = readIntTag(vFormat, 'width', 1080);
  const height = readIntTag(vFormat, 'height', 1920);

  const aFormat = extractTopLevelBlocks(audioBlock, 'format')[0] || '';
  const sampleRate = readIntTag(aFormat, 'samplerate', 48000);
  const audioDepth = readIntTag(aFormat, 'depth', 16);
  const channelCount = readIntTag(audioBlock, 'channelcount', 2);

  const filePathMap = new Map<string, string>();
  const fileBlocks = extractTopLevelBlocks(seqBlock, 'file');
  for (const fb of fileBlocks) {
    const idMatch = fb.match(/<file\s+[^>]*id="([^"]+)"/);
    if (!idMatch) continue;
    const fid = idMatch[1];
    const pu = readTextTag(fb, 'pathurl');
    if (pu && !filePathMap.has(fid)) {
      filePathMap.set(fid, pu);
    }
  }

  const parseTracks = (sectionBlock: string, mediaKind: 'video' | 'audio'): ParsedTrack[] => {
    const trackBlocks = extractTopLevelBlocks(sectionBlock, 'track');
    return trackBlocks.map((tb, idx) => {
      const trackIndex = idx + 1;
      const clipBlocks = extractTopLevelBlocks(tb, 'clipitem');
      const clips: ParsedClipItem[] = clipBlocks.map((cb) => {
        const idMatch = cb.match(/<clipitem\s+[^>]*id="([^"]+)"/);
        const fileMatch = cb.match(/<file\s+[^>]*id="([^"]+)"/);
        const fileId = fileMatch ? fileMatch[1] : '';
        const linkBlocks = extractTopLevelBlocks(cb, 'link');
        const links = linkBlocks.map((lb) => ({
          linkclipref: readTextTag(lb, 'linkclipref'),
          mediatype: readTextTag(lb, 'mediatype'),
          trackindex: readIntTag(lb, 'trackindex', 0),
          clipindex: readIntTag(lb, 'clipindex', 0),
        }));

        const resolvedPathUrl = filePathMap.get(fileId) || '';
        return {
          id: idMatch ? idMatch[1] : '',
          name: readTextTag(cb, 'name'),
          start: readIntTag(cb, 'start', 0),
          end: readIntTag(cb, 'end', 0),
          inFrame: readIntTag(cb, 'in', 0),
          outFrame: readIntTag(cb, 'out', 0),
          duration: readIntTag(cb, 'duration', 0),
          isStill: readTextTag(cb, 'stillframe').toUpperCase() === 'TRUE',
          fileId,
          pathurl: resolvedPathUrl,
          diskPath: decodeFileUrlToDiskPath(resolvedPathUrl),
          mediaKind,
          trackIndex,
          links,
        };
      });

      return {index: trackIndex, mediaKind, clips};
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
    videoTracks: parseTracks(videoBlock, 'video'),
    audioTracks: parseTracks(audioBlock, 'audio'),
    uniqueFilesCount: filePathMap.size,
  };
}

export async function createApp(options: CreateAppOptions = {}): Promise<ServerInstance> {
  const ROOT_DIR = path.resolve(options.rootDir || DEFAULT_ROOT_DIR);
  const TEST_ASSETS_DIR = path.join(ROOT_DIR, 'test_assets');
  const SETTINGS_PATH = path.join(ROOT_DIR, 'settings.json');
  const MANIFEST_PATH = path.join(ROOT_DIR, 'test_manifest.json');
  const SAMPLE_XML_PATH = path.join(ROOT_DIR, 'Threads_Timeline_Sample.xml');
  const FFPROBE_LOG_PATH = path.join(ROOT_DIR, 'FFPROBE_MEME_LOG.json');
  const PROTOTYPE_PY = path.join(ROOT_DIR, 'prototype.py');
  const WORKFLOW_SCANNER_PY = path.join(ROOT_DIR, 'workflow_scanner.py');
  const DTD_PATH = path.join(ROOT_DIR, 'xmeml_v5.dtd');
  const RUNTIME_CONFIG_PATH = path.resolve(options.runtimeConfigPath || DEFAULT_RUNTIME_CONFIG_PATH);
  const DEFAULT_EXPORTS_DIR = path.join(
    process.env.THREADS_USER_DATA_DIR ? path.resolve(process.env.THREADS_USER_DATA_DIR) : ROOT_DIR,
    'exports'
  );

  let latestGeneratedXml: string | null = null;
  let latestGeneratedName = 'Threads_Timeline_Sample.xml';
  let latestGeneratedOutputPath: string | null = null;

  function resolveWorkspaceMediaPath(rawPath: string): string {
    return resolveLocalUserPath(rawPath, 'file', {
      rootDir: ROOT_DIR,
      mustExist: true,
    });
  }

  function resolveWorkspaceDirPath(rawPath: string, mustExist = true): string {
    return resolveLocalUserPath(rawPath, 'dir', {
      rootDir: ROOT_DIR,
      mustExist,
    });
  }

  async function runPythonArgs(
    args: string[],
    runOpts: {requireFfmpeg?: boolean; timeoutMs?: number} = {}
  ): Promise<{stdout: string; stderr: string}> {
    const python = await resolvePythonRuntime({
      rootDir: ROOT_DIR,
      configPath: RUNTIME_CONFIG_PATH,
    });
    if (!python.ok || !python.command) {
      throw new EnvironmentDependencyError(
        python.error || 'Python 3.10+ runtime is not available.',
        503
      );
    }

    let childEnv: NodeJS.ProcessEnv = {
      ...process.env,
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    };
    const tools = await detectFfmpegTools({
      rootDir: ROOT_DIR,
      configPath: RUNTIME_CONFIG_PATH,
    });
    if (runOpts.requireFfmpeg && !tools.ok) {
      throw new EnvironmentDependencyError(
        tools.error || 'FFmpeg / FFprobe executable is missing or cannot execute.',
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
        timeout: runOpts.timeoutMs ?? 120_000,
        windowsHide: true,
      });
      return {stdout: res.stdout, stderr: res.stderr};
    } catch (err: unknown) {
      const e = err as {stdout?: string; stderr?: string; message?: string};
      throw new Error(
        [e.stderr, e.stdout, e.message].filter(Boolean).join('\n').trim() || 'Python execution failed'
      );
    }
  }

  async function runPrototype(
    args: string[],
    runOpts: {requireFfmpeg?: boolean; timeoutMs?: number} = {}
  ): Promise<{stdout: string; stderr: string}> {
    return runPythonArgs([PROTOTYPE_PY, ...args], runOpts);
  }

  async function runWorkflowScanner(
    args: string[],
    runOpts: {requireFfmpeg?: boolean; timeoutMs?: number} = {}
  ): Promise<{stdout: string; stderr: string}> {
    return runPythonArgs([WORKFLOW_SCANNER_PY, ...args], runOpts);
  }

  function resolveAndSanitizeSettings(
    rawSettings: Record<string, unknown>,
    strictOptionalFolders = true
  ) {
    const resolvedSettings = JSON.parse(JSON.stringify(rawSettings)) as {
      timeline?: {default_pop_audio?: string};
      background?: {enabled?: boolean; folder?: string};
      music?: {enabled?: boolean; library_folder?: string};
      [key: string]: unknown;
    };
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

  function resolveAndSanitizeManifest(
    rawManifest: {pop_audio?: string | null; items?: Array<Record<string, unknown>>},
    resolvedSettings: {timeline?: {default_pop_audio?: string}},
    requirePop = true
  ) {
    if (!Array.isArray(rawManifest.items) || rawManifest.items.length === 0) {
      throw new Error('Timeline requires at least one item.');
    }

    const effectivePopPath = rawManifest.pop_audio
      ? resolveWorkspaceMediaPath(String(rawManifest.pop_audio))
      : resolvedSettings.timeline?.default_pop_audio;

    if (requirePop && rawManifest.items.length > 1 && !effectivePopPath) {
      throw new Error('pop_audio is required when timeline has 2 or more items.');
    }

    return {
      pop_audio: effectivePopPath || null,
      items: rawManifest.items.map((item: Record<string, unknown>, idx: number) => ({
        id: String(item.id || `item_${String(idx + 1).padStart(2, '0')}`),
        description: String(item.description || ''),
        image: resolveWorkspaceMediaPath(String(item.image || '')),
        voiceover: resolveWorkspaceMediaPath(String(item.voiceover || '')),
        meme: item.meme_enabled && item.meme ? resolveWorkspaceMediaPath(String(item.meme)) : null,
        meme_enabled: Boolean(item.meme_enabled),
        meme_duration_seconds: Number(item.meme_duration_seconds || 0),
        meme_audio_enabled: item.meme_audio_enabled !== false,
      })),
    };
  }

  const app = express();
  app.use(express.json({limit: '4mb'}));

  let boundHost = options.host || process.env.HOST || '127.0.0.1';
  let boundPort = options.port ?? (process.env.PORT !== undefined ? Number(process.env.PORT) : 3000);

  app.get('/api/health', (_req: Request, res: Response) => {
    res.json({
      ok: true,
      pid: process.pid,
      host: boundHost,
      port: boundPort,
    });
  });

  app.get('/api/environment', async (_req: Request, res: Response) => {
    try {
      const envStatus = await inspectRuntimeEnvironment({
        rootDir: ROOT_DIR,
        configPath: RUNTIME_CONFIG_PATH,
      });
      res.json(envStatus);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to inspect runtime environment';
      res.status(500).json({ok: false, error: msg});
    }
  });

  app.post('/api/environment/config', async (req: Request, res: Response) => {
    try {
      const body = (req.body || {}) as {
        pythonPath?: string;
        ffmpegPath?: string;
        ffprobePath?: string;
      };
      const existing = loadRuntimePathsConfig(RUNTIME_CONFIG_PATH);
      const nextConfig = {
        pythonPath: body.pythonPath !== undefined ? String(body.pythonPath) : existing.pythonPath,
        ffmpegPath: body.ffmpegPath !== undefined ? String(body.ffmpegPath) : existing.ffmpegPath,
        ffprobePath: body.ffprobePath !== undefined ? String(body.ffprobePath) : existing.ffprobePath,
      };
      saveRuntimePathsConfig(RUNTIME_CONFIG_PATH, nextConfig);
      const envStatus = await inspectRuntimeEnvironment({
        rootDir: ROOT_DIR,
        configPath: RUNTIME_CONFIG_PATH,
      });
      res.json(envStatus);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to update runtime configuration';
      res.status(400).json({ok: false, error: msg});
    }
  });

  app.get('/api/state', async (_req: Request, res: Response) => {
    try {
      const settings = JSON.parse(fs.readFileSync(SETTINGS_PATH, 'utf-8'));
      const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf-8'));
      const sampleXml = fs.existsSync(SAMPLE_XML_PATH)
        ? fs.readFileSync(SAMPLE_XML_PATH, 'utf-8')
        : '';
      const ffprobeLog = fs.existsSync(FFPROBE_LOG_PATH)
        ? JSON.parse(fs.readFileSync(FFPROBE_LOG_PATH, 'utf-8'))
        : [];
      const assets = fs.existsSync(TEST_ASSETS_DIR)
        ? fs.readdirSync(TEST_ASSETS_DIR).sort()
        : [];
      const environment = await inspectRuntimeEnvironment({
        rootDir: ROOT_DIR,
        configPath: RUNTIME_CONFIG_PATH,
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
        environment,
      });
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to load workspace state';
      res.status(500).json({error: msg});
    }
  });

  app.post('/api/threads/scan', async (req: Request, res: Response) => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xmeml-threads-'));
    try {
      const body = (req.body || {}) as {
        folder?: string;
        sequence?: {fps_numerator?: number; fps_denominator?: number};
      };
      const resolvedFolder = resolveWorkspaceDirPath(String(body.folder || ''), true);
      const baseSettings = JSON.parse(fs.readFileSync(SETTINGS_PATH, 'utf-8')) as {
        sequence: {fps_numerator: number; fps_denominator: number};
        [key: string]: unknown;
      };
      if (body.sequence?.fps_numerator && body.sequence?.fps_denominator) {
        baseSettings.sequence.fps_numerator = Number(body.sequence.fps_numerator);
        baseSettings.sequence.fps_denominator = Number(body.sequence.fps_denominator);
      }
      const tmpSettings = path.join(tmpDir, 'settings.json');
      fs.writeFileSync(tmpSettings, JSON.stringify(baseSettings, null, 2), 'utf-8');

      const out = await runWorkflowScanner(
        ['--scan-threads', resolvedFolder, '--settings', tmpSettings],
        {requireFfmpeg: true, timeoutMs: 120_000}
      );
      res.json(JSON.parse(out.stdout));
    } catch (err: unknown) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : 'Failed to scan Threads folder';
      res.status(status).json({
        exists: false,
        endpoint: 'POST /api/threads/scan',
        error: msg,
      });
    } finally {
      fs.rmSync(tmpDir, {recursive: true, force: true});
    }
  });

  app.post('/api/background/scan', async (req: Request, res: Response) => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xmeml-bg-'));
    try {
      const body = (req.body || {}) as {
        folder?: string;
        requiredFrames?: number;
        handleSeconds?: number;
        settings?: Record<string, unknown>;
      };
      const resolvedFolder = resolveWorkspaceDirPath(String(body.folder || ''), true);
      const settingsObj = body.settings
        ? JSON.parse(JSON.stringify(body.settings))
        : JSON.parse(fs.readFileSync(SETTINGS_PATH, 'utf-8'));
      const tmpSettings = path.join(tmpDir, 'settings.json');
      fs.writeFileSync(tmpSettings, JSON.stringify(settingsObj, null, 2), 'utf-8');

      const args = ['--scan-background', resolvedFolder, '--settings', tmpSettings];
      if (typeof body.requiredFrames === 'number' && body.requiredFrames > 0) {
        args.push('--required-frames', String(Math.round(body.requiredFrames)));
      }
      if (typeof body.handleSeconds === 'number' && body.handleSeconds >= 0) {
        args.push('--handle-seconds', String(body.handleSeconds));
      }

      const out = await runWorkflowScanner(args, {requireFfmpeg: true, timeoutMs: 120_000});
      res.json(JSON.parse(out.stdout));
    } catch (err: unknown) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : 'Failed to scan Background folder';
      res.status(status).json({
        exists: false,
        endpoint: 'POST /api/background/scan',
        error: msg,
      });
    } finally {
      fs.rmSync(tmpDir, {recursive: true, force: true});
    }
  });

  app.post('/api/plan/preview', async (req: Request, res: Response) => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xmeml-plan-'));
    try {
      const body = (req.body || {}) as {
        settings?: Record<string, unknown>;
        manifest?: {pop_audio?: string | null; items?: Array<Record<string, unknown>>};
        urlHost?: string;
      };
      const rawSettings = (body.settings ??
        JSON.parse(fs.readFileSync(SETTINGS_PATH, 'utf-8'))) as Record<string, unknown>;
      const resolvedSettings = resolveAndSanitizeSettings(rawSettings, false);
      const rawManifest = (body.manifest ??
        JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf-8'))) as {
        pop_audio?: string | null;
        items?: Array<Record<string, unknown>>;
      };
      const resolvedManifest = resolveAndSanitizeManifest(rawManifest, resolvedSettings, true);
      const urlHost = typeof body.urlHost === 'string' ? body.urlHost : 'localhost';

      const tmpSettings = path.join(tmpDir, 'settings.json');
      const tmpManifest = path.join(tmpDir, 'manifest.json');
      fs.writeFileSync(tmpSettings, JSON.stringify(resolvedSettings, null, 2), 'utf-8');
      fs.writeFileSync(tmpManifest, JSON.stringify(resolvedManifest, null, 2), 'utf-8');

      const out = await runWorkflowScanner(
        [
          '--preview-plan',
          '--manifest',
          tmpManifest,
          '--settings',
          tmpSettings,
          '--url-host',
          urlHost,
        ],
        {requireFfmpeg: true, timeoutMs: 120_000}
      );
      res.json(JSON.parse(out.stdout));
    } catch (err: unknown) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : 'Failed to preview timeline plan';
      res.status(status).json({
        ok: false,
        endpoint: 'POST /api/plan/preview',
        error: msg,
      });
    } finally {
      fs.rmSync(tmpDir, {recursive: true, force: true});
    }
  });

  app.get('/api/music/scan', async (req: Request, res: Response) => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xmeml-music-'));
    try {
      const settingsObj = JSON.parse(fs.readFileSync(SETTINGS_PATH, 'utf-8')) as {
        sequence: {fps_numerator: number; fps_denominator: number};
        music?: {library_folder?: string};
      };
      const rawDir = String(
        req.query.libraryDir ?? settingsObj.music?.library_folder ?? 'Music_Library'
      ).trim();
      const resolvedDir = resolveWorkspaceDirPath(rawDir, false);
      if (!fs.existsSync(resolvedDir) || !fs.statSync(resolvedDir).isDirectory()) {
        res.json({
          exists: false,
          library_root: resolvedDir,
          categories: [],
          scanned: [],
        });
        return;
      }

      const fpsNum = Number.parseInt(String(req.query.fpsNum ?? ''), 10);
      const fpsDen = Number.parseInt(String(req.query.fpsDen ?? ''), 10);
      let effectiveSettingsPath = SETTINGS_PATH;
      if (Number.isFinite(fpsNum) && fpsNum > 0 && Number.isFinite(fpsDen) && fpsDen > 0) {
        const tmpSettingsObj = JSON.parse(JSON.stringify(settingsObj)) as typeof settingsObj;
        tmpSettingsObj.sequence.fps_numerator = fpsNum;
        tmpSettingsObj.sequence.fps_denominator = fpsDen;
        effectiveSettingsPath = path.join(tmpDir, 'settings.json');
        fs.writeFileSync(effectiveSettingsPath, JSON.stringify(tmpSettingsObj, null, 2), 'utf-8');
      }

      const args = ['--music-scan', resolvedDir, '--settings', effectiveSettingsPath];
      const category = String(req.query.category ?? '').trim();
      if (category) {
        args.push('--music-category', category);
      }
      const reqFrames = Number.parseInt(String(req.query.requiredFrames ?? ''), 10);
      if (Number.isFinite(reqFrames) && reqFrames > 0) {
        args.push('--music-required-frames', String(reqFrames));
      }

      const scanOut = await runPrototype(args, {requireFfmpeg: true});
      const parsed = JSON.parse(scanOut.stdout);
      res.json({exists: true, ...parsed});
    } catch (err: unknown) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : 'Music Library scan failed';
      res.status(status).json({
        exists: false,
        endpoint: 'GET /api/music/scan',
        error: msg,
      });
    } finally {
      fs.rmSync(tmpDir, {recursive: true, force: true});
    }
  });

  app.post('/api/generate', async (req: Request, res: Response) => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xmeml-gen-'));
    try {
      const body = (req.body || {}) as {
        settings?: Record<string, unknown>;
        manifest?: {pop_audio?: string | null; items?: Array<Record<string, unknown>>};
        memeAudioMode?: string;
        urlHost?: string;
        outputPath?: string;
        outputDir?: string;
      };

      const settingsObj = (body.settings ??
        JSON.parse(fs.readFileSync(SETTINGS_PATH, 'utf-8'))) as Record<string, unknown>;
      const resolvedSettings = resolveAndSanitizeSettings(settingsObj);

      const rawManifest = (body.manifest ??
        JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf-8'))) as {
        pop_audio?: string | null;
        items?: Array<Record<string, unknown>>;
      };
      const memeAudioMode = body.memeAudioMode === 'embedded' ? 'embedded' : 'wav_fallback';
      const urlHost = typeof body.urlHost === 'string' ? body.urlHost : 'localhost';

      const resolvedManifest = resolveAndSanitizeManifest(rawManifest, resolvedSettings, true);

      let persistentOutputXml: string;
      if (typeof body.outputPath === 'string' && body.outputPath.trim()) {
        const cleaned = body.outputPath.trim();
        const absCandidate = path.isAbsolute(cleaned) ? cleaned : path.resolve(ROOT_DIR, cleaned);
        persistentOutputXml = validateSaveXmlTarget(absCandidate);
      } else if (typeof body.outputDir === 'string' && body.outputDir.trim()) {
        const outDir = resolveWorkspaceDirPath(body.outputDir.trim(), false);
        fs.mkdirSync(outDir, {recursive: true});
        persistentOutputXml = path.join(outDir, 'Threads_Timeline_Generated.xml');
      } else {
        fs.mkdirSync(DEFAULT_EXPORTS_DIR, {recursive: true});
        persistentOutputXml = path.join(DEFAULT_EXPORTS_DIR, 'Threads_Timeline_Generated.xml');
      }

      fs.mkdirSync(path.dirname(persistentOutputXml), {recursive: true});

      const tmpSettingsPath = path.join(tmpDir, 'settings.json');
      const tmpManifestPath = path.join(tmpDir, 'manifest.json');
      const tmpFfprobeLog = path.join(tmpDir, 'ffprobe_log.json');

      fs.writeFileSync(tmpSettingsPath, JSON.stringify(resolvedSettings, null, 2), 'utf-8');
      fs.writeFileSync(tmpManifestPath, JSON.stringify(resolvedManifest, null, 2), 'utf-8');

      const exportOut = await runWorkflowScanner(
        [
          '--export-and-verify',
          '--manifest',
          tmpManifestPath,
          '--settings',
          tmpSettingsPath,
          '--output',
          persistentOutputXml,
          '--meme-audio-mode',
          memeAudioMode,
          '--url-host',
          urlHost,
          '--ffprobe-log',
          tmpFfprobeLog,
          '--dtd',
          DTD_PATH,
        ],
        {requireFfmpeg: true, timeoutMs: 180_000}
      );

      const exportData = JSON.parse(exportOut.stdout) as {
        ok: boolean;
        output_path: string;
        output_name: string;
        derived_audio_dir: string | null;
        derived_wavs: Array<{name: string; path: string}>;
        media_check: {
          total_files: number;
          existing_files: number;
          missing_files: string[];
          all_files_online: boolean;
        };
        summary: ParsedSequenceSummary;
        generation_report: string;
        validation_report: string;
        media_report: string;
        meme_audio_report: string;
        background_report?: string | null;
        music_report?: string | null;
      };

      const xmlContent = fs.readFileSync(exportData.output_path, 'utf-8');
      const ffprobeLog = fs.existsSync(tmpFfprobeLog)
        ? JSON.parse(fs.readFileSync(tmpFfprobeLog, 'utf-8'))
        : [];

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
          backgroundReport: exportData.background_report ?? undefined,
          musicReport: exportData.music_report ?? undefined,
        },
      });
    } catch (err: unknown) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : 'XMEML generation failed';
      res.status(status).json({
        ok: false,
        endpoint: 'POST /api/generate',
        error: msg,
      });
    } finally {
      fs.rmSync(tmpDir, {recursive: true, force: true});
    }
  });

  app.post('/api/validate', async (req: Request, res: Response) => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xmeml-val-'));
    try {
      const body = (req.body || {}) as {xml?: string};
      const xml = String(body.xml || '');
      if (!xml.trim()) {
        res.status(400).json({error: 'XML content is required.'});
        return;
      }
      const xmlPath = path.join(tmpDir, 'input.xml');
      fs.writeFileSync(xmlPath, xml, 'utf-8');

      const valOut = await runPrototype(['--validate', xmlPath, '--dtd', DTD_PATH]);
      const mediaOut = await runPrototype(['--media-report', xmlPath]);
      const memeOut = await runPrototype(['--meme-audio-report', xmlPath]);

      res.json({
        valid: true,
        validation: valOut.stdout.trim(),
        mediaReport: mediaOut.stdout.trim(),
        memeAudioReport: memeOut.stdout.trim(),
        summary: parseXmemlSummary(xml),
      });
    } catch (err: unknown) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 400;
      const msg = err instanceof Error ? err.message : 'Validation failed';
      res.status(status).json({valid: false, error: msg});
    } finally {
      fs.rmSync(tmpDir, {recursive: true, force: true});
    }
  });

  app.post('/api/run-tests', async (_req: Request, res: Response) => {
    try {
      const result = await runPythonArgs(
        ['-m', 'unittest', 'test_timeline.py', '-v'],
        {requireFfmpeg: true, timeoutMs: 300_000}
      );
      const output = [result.stdout, result.stderr].filter(Boolean).join('\n').trim();
      res.json({ok: true, output});
    } catch (err: unknown) {
      const status = err instanceof EnvironmentDependencyError ? err.statusCode : 500;
      const e = err as {stdout?: string; stderr?: string; message?: string};
      const output = [e.stdout, e.stderr, e.message].filter(Boolean).join('\n').trim();
      res.status(status).json({ok: false, output});
    }
  });

  app.get('/api/download-xml', (_req: Request, res: Response) => {
    const xml =
      latestGeneratedXml ??
      (fs.existsSync(SAMPLE_XML_PATH) ? fs.readFileSync(SAMPLE_XML_PATH, 'utf-8') : '');
    if (!xml) {
      res.status(404).json({error: 'No XML available'});
      return;
    }
    res.setHeader('Content-Type', 'application/xml; charset=utf-8');
    res.setHeader('Content-Disposition', `attachment; filename="${latestGeneratedName}"`);
    res.send(xml);
  });

  app.get('/api/assets/:filename', (req: Request, res: Response) => {
    try {
      const rawName = decodeURIComponent(String(req.params.filename || ''));
      const resolved = path.resolve(TEST_ASSETS_DIR, rawName);
      if (!resolved.startsWith(TEST_ASSETS_DIR + path.sep)) {
        res.status(403).json({error: 'Forbidden'});
        return;
      }
      if (!fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
        res.status(404).json({error: 'Asset not found'});
        return;
      }
      res.sendFile(resolved);
    } catch {
      res.status(400).json({error: 'Invalid asset name'});
    }
  });

  app.get('/api/media-preview', (req: Request, res: Response) => {
    try {
      const rawPath = String(req.query.path ?? '').trim();
      const resolved = resolveWorkspaceMediaPath(rawPath);
      const ext = path.extname(resolved).toLowerCase();
      if (!PREVIEWABLE_MEDIA_EXTENSIONS.has(ext)) {
        res.status(403).json({error: `Preview unsupported for file extension: ${ext || '(none)'}`});
        return;
      }
      res.sendFile(resolved);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Media file unavailable';
      res.status(400).json({error: msg});
    }
  });

  const nodeEnv = options.nodeEnv ?? process.env.NODE_ENV ?? 'development';
  let viteClose: (() => Promise<void>) | null = null;
  if (nodeEnv !== 'production') {
    const {createServer: createViteServer} = await import('vite');
    const vite = await createViteServer({
      server: {middlewareMode: true},
      appType: 'spa',
    });
    app.use(vite.middlewares);
    viteClose = () => vite.close();
  } else {
    const distDir = path.join(ROOT_DIR, 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req: Request, res: Response) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  const server = http.createServer(app);
  await new Promise<void>((resolve, reject) => {
    const onError = (err: Error) => reject(err);
    server.once('error', onError);
    server.listen(boundPort, boundHost, () => {
      server.removeListener('error', onError);
      const addr = server.address();
      if (addr && typeof addr === 'object') {
        boundHost = addr.address;
        boundPort = addr.port;
      }
      resolve();
    });
  });

  const url = `http://${boundHost}:${boundPort}`;
  console.log(`THREADS_BACKEND_READY ${JSON.stringify({host: boundHost, port: boundPort, url})}`);
  console.log(`Threads Timeline Builder server running on ${url}`);

  let closed = false;
  const close = async () => {
    if (closed) return;
    closed = true;
    await new Promise<void>((resolve) => {
      server.close(() => resolve());
      if (typeof server.closeAllConnections === 'function') {
        server.closeAllConnections();
      }
    });
    if (viteClose) {
      await viteClose();
    }
  };

  return {app, server, host: boundHost, port: boundPort, url, close};
}

class EnvironmentDependencyError extends Error {
  statusCode: number;
  constructor(message: string, statusCode = 503) {
    super(message);
    this.name = 'EnvironmentDependencyError';
    this.statusCode = statusCode;
  }
}

const isMainModule = (() => {
  if (!process.argv[1]) return false;
  try {
    return path.resolve(fileURLToPath(import.meta.url)) === path.resolve(process.argv[1]);
  } catch {
    return false;
  }
})();

if (isMainModule) {
  createApp()
    .then((instance) => {
      const shutdown = () => {
        void instance.close().finally(() => process.exit(0));
      };
      process.once('SIGINT', shutdown);
      process.once('SIGTERM', shutdown);
    })
    .catch((err) => {
      console.error('Failed to start Threads Timeline Builder backend:', err);
      process.exit(1);
    });
}
