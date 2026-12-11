import fs from 'node:fs';
import path from 'node:path';
import type {
  DesktopPreferences,
  DirectoryKind,
  MediaFileKind,
  SaveXmlResult,
} from './desktopTypes.ts';

export interface FileDialogFilter {
  name: string;
  extensions: string[];
}

export const MEME_VIDEO_EXTENSIONS = ['mp4', 'mov', 'mkv', 'm4v', 'avi', 'webm'];
export const POP_AUDIO_EXTENSIONS = ['mp3', 'wav', 'm4a', 'aac', 'flac', 'ogg'];
export const IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'webp', 'bmp', 'tif', 'tiff'];

export function getDialogFiltersForKind(kind: MediaFileKind, platform: NodeJS.Platform = process.platform): FileDialogFilter[] {
  switch (kind) {
    case 'memeVideo':
      return [
        {name: 'Meme Video Files', extensions: MEME_VIDEO_EXTENSIONS},
        {name: 'All Files', extensions: ['*']},
      ];
    case 'popAudio':
    case 'voiceover':
      return [
        {
          name: kind === 'popAudio' ? 'Pop SFX Audio Files' : 'Voiceover Audio Files',
          extensions: POP_AUDIO_EXTENSIONS,
        },
        {name: 'All Files', extensions: ['*']},
      ];
    case 'image':
      return [
        {name: 'Threads Image Files', extensions: IMAGE_EXTENSIONS},
        {name: 'All Files', extensions: ['*']},
      ];
    case 'executable':
      return platform === 'win32'
        ? [
            {name: 'Executable Files', extensions: ['exe', 'bat', 'cmd']},
            {name: 'All Files', extensions: ['*']},
          ]
        : [{name: 'All Files', extensions: ['*']}];
    case 'media':
    default:
      return [
        {
          name: 'Media Files',
          extensions: [...IMAGE_EXTENSIONS, ...MEME_VIDEO_EXTENSIONS, ...POP_AUDIO_EXTENSIONS],
        },
        {name: 'All Files', extensions: ['*']},
      ];
  }
}

export const XML_SAVE_FILTERS: FileDialogFilter[] = [
  {name: 'Final Cut Pro 7 XML (XMEML)', extensions: ['xml']},
];

const PREFERENCE_KEYS: Array<keyof DesktopPreferences> = [
  'recentThreadsFolder',
  'recentBackgroundFolder',
  'recentMusicLibraryFolder',
  'recentOutputFolder',
  'lastSelectedOutputXml',
  'lastSelectedPopAudio',
  'lastSelectedMemeVideo',
  'pythonPath',
  'ffmpegPath',
  'ffprobePath',
];

const URI_SCHEME_RE = /^[a-zA-Z][a-zA-Z0-9+.-]{1,}:/;
const WINDOWS_DRIVE_ABS_RE = /^[a-zA-Z]:[\\/]/;
const WINDOWS_INVALID_BODY_CHARS_RE = /[<>"|?*]/;
const WINDOWS_BLOCKED_PREFIXES_RE = /^([a-zA-Z]:)?[\\/](Windows|System Volume Information|\$Recycle\.Bin)([\\/]|$)/i;
const POSIX_BLOCKED_PREFIXES_RE = /^\/(etc|proc|sys|dev|boot|sbin|usr\/sbin)(\/|$)/;

function cleanPathString(rawInput: string, label: string): string {
  const cleaned = String(rawInput ?? '').trim();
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
  return cleaned;
}

function assertValidPlatformPath(
  cleaned: string,
  label: string,
  platform: NodeJS.Platform
): string {
  const pApi = platform === 'win32' ? path.win32 : path.posix;
  if (platform === 'win32') {
    if (!WINDOWS_DRIVE_ABS_RE.test(cleaned) && !cleaned.startsWith('\\\\')) {
      throw new Error(`${label} must be an absolute local path (e.g. C:\\, D:\\, E:\\): ${cleaned}`);
    }
    const body = WINDOWS_DRIVE_ABS_RE.test(cleaned) ? cleaned.slice(2) : cleaned;
    if (WINDOWS_INVALID_BODY_CHARS_RE.test(body)) {
      throw new Error(`${label} contains invalid Windows path characters: ${cleaned}`);
    }
    const resolved = pApi.resolve(cleaned);
    if (WINDOWS_BLOCKED_PREFIXES_RE.test(resolved)) {
      throw new Error(`Access to protected Windows system directory is not allowed: ${cleaned}`);
    }
    return resolved;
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

export function validateExistingDirectory(
  rawPath: string,
  options: {
    platform?: NodeJS.Platform;
    existsFn?: (p: string) => boolean;
    statFn?: (p: string) => {isDirectory: () => boolean};
  } = {}
): string {
  const platform = options.platform ?? process.platform;
  const cleaned = cleanPathString(rawPath, 'Directory path');
  const resolved = assertValidPlatformPath(cleaned, 'Directory path', platform);
  const existsFn = options.existsFn ?? fs.existsSync;
  const statFn = options.statFn ?? fs.statSync;

  if (!existsFn(resolved)) {
    throw new Error(`Folder does not exist: ${resolved}`);
  }
  const st = statFn(resolved);
  if (!st.isDirectory()) {
    throw new Error(`Selected path is not a folder: ${resolved}`);
  }
  return resolved;
}

export function validateExistingFile(
  rawPath: string,
  options: {
    platform?: NodeJS.Platform;
    existsFn?: (p: string) => boolean;
    statFn?: (p: string) => {isFile: () => boolean};
  } = {}
): string {
  const platform = options.platform ?? process.platform;
  const cleaned = cleanPathString(rawPath, 'File path');
  const resolved = assertValidPlatformPath(cleaned, 'File path', platform);
  const existsFn = options.existsFn ?? fs.existsSync;
  const statFn = options.statFn ?? fs.statSync;

  if (!existsFn(resolved)) {
    throw new Error(`File does not exist: ${resolved}`);
  }
  const st = statFn(resolved);
  if (!st.isFile()) {
    throw new Error(`Selected path is not a file: ${resolved}`);
  }
  return resolved;
}

export function validateSaveXmlTarget(
  rawPath: string,
  platform: NodeJS.Platform = process.platform
): string {
  const cleaned = cleanPathString(rawPath, 'XML output path');
  const withExt = /\.xml$/i.test(cleaned) ? cleaned : `${cleaned}.xml`;
  return assertValidPlatformPath(withExt, 'XML output path', platform);
}

export function writeXmlSafely(
  targetPath: string,
  xmlContent: string,
  platform: NodeJS.Platform = process.platform
): SaveXmlResult {
  try {
    const validated = validateSaveXmlTarget(targetPath, platform);
    const parentDir = (platform === 'win32' ? path.win32 : path.posix).dirname(validated);
    fs.mkdirSync(parentDir, {recursive: true});
    fs.writeFileSync(validated, xmlContent, 'utf-8');
    return {
      canceled: false,
      filePath: validated,
      saved: true,
    };
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : 'Failed to write XML output file.';
    return {
      canceled: false,
      filePath: targetPath,
      saved: false,
      error: msg,
    };
  }
}

export function loadDesktopPreferences(prefsFilePath: string): DesktopPreferences {
  try {
    if (!fs.existsSync(prefsFilePath) || !fs.statSync(prefsFilePath).isFile()) {
      return {};
    }
    const raw = JSON.parse(fs.readFileSync(prefsFilePath, 'utf-8')) as Record<string, unknown>;
    const prefs: DesktopPreferences = {};
    for (const key of PREFERENCE_KEYS) {
      const val = raw[key];
      if (typeof val === 'string' && val.trim() && !/[\0\r\n]/.test(val)) {
        prefs[key] = val.trim();
      }
    }
    return prefs;
  } catch {
    return {};
  }
}

export function saveDesktopPreferences(
  prefsFilePath: string,
  patch: Partial<DesktopPreferences>
): DesktopPreferences {
  const current = loadDesktopPreferences(prefsFilePath);
  const merged: DesktopPreferences = {...current};

  for (const key of PREFERENCE_KEYS) {
    if (!(key in patch)) continue;
    const rawVal = patch[key];
    if (rawVal === undefined || rawVal === null || String(rawVal).trim() === '') {
      delete merged[key];
      continue;
    }
    const cleaned = String(rawVal).trim();
    if (/[\0\r\n]/.test(cleaned)) {
      throw new Error(`Invalid control character in preference "${key}".`);
    }
    merged[key] = cleaned;
  }

  const dir = path.dirname(prefsFilePath);
  fs.mkdirSync(dir, {recursive: true});
  const tmpPath = `${prefsFilePath}.tmp-${process.pid}-${Date.now()}`;
  fs.writeFileSync(tmpPath, JSON.stringify(merged, null, 2) + '\n', 'utf-8');
  fs.renameSync(tmpPath, prefsFilePath);
  return merged;
}

export function preferenceKeyForDirectoryKind(
  kind?: DirectoryKind
): keyof DesktopPreferences | null {
  switch (kind) {
    case 'threads':
      return 'recentThreadsFolder';
    case 'background':
      return 'recentBackgroundFolder';
    case 'music':
      return 'recentMusicLibraryFolder';
    case 'output':
      return 'recentOutputFolder';
    default:
      return null;
  }
}
