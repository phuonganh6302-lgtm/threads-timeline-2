import {spawn} from 'node:child_process';
import fs from 'node:fs';
import {createRequire} from 'node:module';
import path from 'node:path';

const require = createRequire(import.meta.url);
const rootDir = process.cwd();

const requiredPaths = [
  path.join(rootDir, 'dist', 'index.html'),
  path.join(rootDir, 'dist-electron', 'main.cjs'),
  path.join(rootDir, 'dist-electron', 'preload.cjs'),
  path.join(rootDir, 'dist-server', 'server.mjs'),
];

for (const reqPath of requiredPaths) {
  if (!fs.existsSync(reqPath)) {
    console.error(`Missing built artifact: ${reqPath}. Run "npm run build" first.`);
    process.exit(1);
  }
}

const electronBinary = require('electron');
if (typeof electronBinary !== 'string' || !electronBinary) {
  console.error('Electron binary path was not found. Run "npm ci" or "npm install" first.');
  process.exit(1);
}

const childEnv = {
  ...process.env,
  NODE_ENV: 'production',
};
delete childEnv.THREADS_DESKTOP_DEV;
delete childEnv.ELECTRON_RUN_AS_NODE;

const child = spawn(electronBinary, [rootDir], {
  cwd: rootDir,
  env: childEnv,
  stdio: 'inherit',
  shell: false,
});

child.on('exit', (code, signal) => {
  if (signal) {
    process.exit(1);
  }
  process.exit(code ?? 0);
});
