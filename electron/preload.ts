import {contextBridge, ipcRenderer} from 'electron';
import type {
  DesktopAppInfo,
  DesktopBridge,
  DesktopPreferences,
  DialogPathResult,
  DirectoryKind,
  MediaFileKind,
  OpenFolderResult,
  SaveXmlOptions,
  SaveXmlResult,
} from './desktopTypes.ts';

const bridge: DesktopBridge = {
  isElectron: true,
  platform: process.platform,
  getAppInfo: (): Promise<DesktopAppInfo> => ipcRenderer.invoke('desktop:get-app-info'),
  selectDirectory: (options?: {
    title?: string;
    defaultPath?: string;
    kind?: DirectoryKind;
  }): Promise<DialogPathResult> => ipcRenderer.invoke('desktop:select-directory', options ?? {}),
  selectFile: (options: {
    kind: MediaFileKind;
    title?: string;
    defaultPath?: string;
  }): Promise<DialogPathResult> => ipcRenderer.invoke('desktop:select-file', options),
  saveXmlDialog: (options?: SaveXmlOptions): Promise<SaveXmlResult> =>
    ipcRenderer.invoke('desktop:save-xml', options ?? {}),
  openFolder: (folderPath: string): Promise<OpenFolderResult> =>
    ipcRenderer.invoke('desktop:open-folder', folderPath),
  getPreferences: (): Promise<DesktopPreferences> => ipcRenderer.invoke('desktop:get-preferences'),
  savePreferences: (patch: Partial<DesktopPreferences>): Promise<DesktopPreferences> =>
    ipcRenderer.invoke('desktop:save-preferences', patch),
};

contextBridge.exposeInMainWorld('desktopBridge', bridge);
