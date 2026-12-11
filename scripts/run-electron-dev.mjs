import {execFileSync, spawn} from 'node:child_process';
import {createRequire} from 'node:module';
import path from 'node:path';

const require = createRequire(import.meta.url);
const rootDir = process.cwd();

execFileSync(process.execPath, [path.join(rootDir, 'scripts', 'build-desktop.mjs'), '--electron-only'], {
  cwd: rootDir,
  stdio: 'inherit',
});

const electronBinary = require('electron');
if (typeof electronBinary !== 'string' || !electronBinary) {
  console.error('Electron binary path was not found. Run "npm ci" or "npm install" first.');
  process.exit(1);
}

const childEnv = {
  ...process.env,
  NODE_ENV: 'development',
  THREADS_DESKTOP_DEV: '1',
};
delete childEnv.ELECTRON_RUN_AS_NODE;

const child = spawn(electronBinary, [rootDir], {
  cwd: rootDir,
  env: childEnv,
  stdio: 'inherit',
  shell: false,
});

const forwardSignal = (sig) => {
  try {
    child.kill(sig);
  } catch {
    // Ignore if already exited
  }
};

process.on('SIGINT', () => forwardSignal('SIGINT'));
process.on('SIGTERM', () => forwardSignal('SIGTERM'));

child.on('exit', (code, signal) => {
  if (signal) {
    process.exit(1);
  }
  process.exit(code ?? 0);
});
