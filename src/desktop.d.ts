import type {DesktopBridge} from '../electron/desktopTypes.ts';

declare global {
  interface Window {
    desktopBridge?: DesktopBridge;
  }
}

export {};
