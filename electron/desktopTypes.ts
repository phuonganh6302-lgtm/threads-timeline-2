export type DirectoryKind = 'threads' | 'background' | 'music' | 'output' | 'general';

export type MediaFileKind = 'memeVideo' | 'popAudio' | 'image' | 'voiceover' | 'media' | 'executable';

export interface DesktopPreferences {
  recentThreadsFolder?: string;
  recentBackgroundFolder?: string;
  recentMusicLibraryFolder?: string;
  recentOutputFolder?: string;
  lastSelectedOutputXml?: string;
  lastSelectedPopAudio?: string;
  lastSelectedMemeVideo?: string;
  pythonPath?: string;
  ffmpegPath?: string;
  ffprobePath?: string;
}

export interface DialogPathResult {
  canceled: boolean;
  path: string | null;
  error?: string;
}

export interface SaveXmlOptions {
  defaultPath?: string;
  xmlContent?: string;
}

export interface SaveXmlResult {
  canceled: boolean;
  filePath: string | null;
  saved: boolean;
  error?: string;
}

export interface OpenFolderResult {
  ok: boolean;
  path?: string;
  error?: string;
}

export interface DesktopAppInfo {
  isElectron: boolean;
  appName: string;
  appVersion: string;
  platform: string;
  userDataDir: string;
  preferencesPath: string;
  runtimeConfigPath: string;
  backendUrl: string;
  backendPid: number | null;
}

export interface DesktopBridge {
  isElectron: true;
  platform: string;
  getAppInfo: () => Promise<DesktopAppInfo>;
  selectDirectory: (options?: {
    title?: string;
    defaultPath?: string;
    kind?: DirectoryKind;
  }) => Promise<DialogPathResult>;
  selectFile: (options: {
    kind: MediaFileKind;
    title?: string;
    defaultPath?: string;
  }) => Promise<DialogPathResult>;
  saveXmlDialog: (options?: SaveXmlOptions) => Promise<SaveXmlResult>;
  openFolder: (folderPath: string) => Promise<OpenFolderResult>;
  getPreferences: () => Promise<DesktopPreferences>;
  savePreferences: (patch: Partial<DesktopPreferences>) => Promise<DesktopPreferences>;
}
