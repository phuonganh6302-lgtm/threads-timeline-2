import {build} from 'esbuild';
import fs from 'node:fs';
import path from 'node:path';

const electronOnly = process.argv.includes('--electron-only');
const rootDir = process.cwd();

fs.mkdirSync(path.join(rootDir, 'dist-electron'), {recursive: true});

await build({
  entryPoints: [path.join(rootDir, 'electron', 'main.ts')],
  outfile: path.join(rootDir, 'dist-electron', 'main.cjs'),
  bundle: true,
  platform: 'node',
  target: 'node22',
  format: 'cjs',
  external: ['electron'],
  sourcemap: false,
  logLevel: 'info',
});

await build({
  entryPoints: [path.join(rootDir, 'electron', 'preload.ts')],
  outfile: path.join(rootDir, 'dist-electron', 'preload.cjs'),
  bundle: true,
  platform: 'node',
  target: 'node22',
  format: 'cjs',
  external: ['electron'],
  sourcemap: false,
  logLevel: 'info',
});

if (!electronOnly) {
  fs.mkdirSync(path.join(rootDir, 'dist-server'), {recursive: true});
  await build({
    entryPoints: [path.join(rootDir, 'server.ts')],
    outfile: path.join(rootDir, 'dist-server', 'server.mjs'),
    bundle: true,
    platform: 'node',
    target: 'node22',
    format: 'esm',
    packages: 'external',
    external: ['vite', 'tsx'],
    sourcemap: false,
    logLevel: 'info',
  });
}
