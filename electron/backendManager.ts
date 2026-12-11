import {execFile, spawn} from 'node:child_process';
import type {ChildProcess} from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import {promisify} from 'node:util';

const execFileAsync = promisify(execFile);

export interface BackendLaunchSpec {
  command: string;
  args: string[];
  env: NodeJS.ProcessEnv;
  cwd: string;
  mode: 'dev' | 'packaged';
}

export interface BackendManagerOptions {
  appRoot: string;
  userDataDir: string;
  runtimeConfigPath: string;
  isDev: boolean;
  host?: string;
  port?: number;
  startupTimeoutMs?: number;
  nodeExecPath?: string;
  useElectronAsNode?: boolean;
  platform?: NodeJS.Platform;
  baseEnv?: NodeJS.ProcessEnv;
}

export interface RunningBackendInfo {
  pid: number;
  host: string;
  port: number;
  url: string;
  mode: 'dev' | 'packaged';
}

export function resolveBackendLaunchSpec(options: BackendManagerOptions): BackendLaunchSpec {
  const appRoot = path.resolve(options.appRoot);
  const host = options.host || '127.0.0.1';
  const port = options.port ?? 0;
  const baseEnv: NodeJS.ProcessEnv = {...(options.baseEnv ?? process.env)};

  const env: NodeJS.ProcessEnv = {
    ...baseEnv,
    HOST: host,
    PORT: String(port),
    NODE_ENV: options.isDev ? 'development' : 'production',
    THREADS_APP_ROOT: appRoot,
    THREADS_USER_DATA_DIR: path.resolve(options.userDataDir),
    THREADS_RUNTIME_CONFIG_PATH: path.resolve(options.runtimeConfigPath),
  };

  if (options.useElectronAsNode !== false) {
    env.ELECTRON_RUN_AS_NODE = '1';
  }

  const command = options.nodeExecPath || process.execPath;

  if (options.isDev) {
    const tsxCli = path.join(appRoot, 'node_modules', 'tsx', 'dist', 'cli.mjs');
    const serverTs = path.join(appRoot, 'server.ts');
    if (!fs.existsSync(tsxCli)) {
      throw new Error(`Development tsx runner not found: ${tsxCli}`);
    }
    if (!fs.existsSync(serverTs)) {
      throw new Error(`Backend TypeScript entry not found: ${serverTs}`);
    }
    return {
      command,
      args: [tsxCli, serverTs],
      env,
      cwd: appRoot,
      mode: 'dev',
    };
  }

  const builtServer = path.join(appRoot, 'dist-server', 'server.mjs');
  if (!fs.existsSync(builtServer)) {
    throw new Error(
      `Compiled backend bundle not found: ${builtServer}. Run "npm run build" before starting packaged mode.`
    );
  }

  return {
    command,
    args: [builtServer],
    env,
    cwd: appRoot,
    mode: 'packaged',
  };
}

export function probeHealthEndpoint(
  url: string,
  timeoutMs = 1500
): Promise<{ok: boolean; pid?: number; host?: string; port?: number}> {
  return new Promise((resolve) => {
    const req = http.get(url, {timeout: timeoutMs}, (res) => {
      let body = '';
      res.setEncoding('utf-8');
      res.on('data', (chunk) => {
        body += chunk;
      });
      res.on('end', () => {
        if (res.statusCode !== 200) {
          resolve({ok: false});
          return;
        }
        try {
          const parsed = JSON.parse(body) as {ok?: boolean; pid?: number; host?: string; port?: number};
          resolve({
            ok: Boolean(parsed.ok),
            pid: typeof parsed.pid === 'number' ? parsed.pid : undefined,
            host: typeof parsed.host === 'string' ? parsed.host : undefined,
            port: typeof parsed.port === 'number' ? parsed.port : undefined,
          });
        } catch {
          resolve({ok: false});
        }
      });
    });

    req.on('timeout', () => {
      req.destroy();
      resolve({ok: false});
    });
    req.on('error', () => {
      resolve({ok: false});
    });
  });
}

export class BackendManager {
  private readonly options: BackendManagerOptions;
  private child: ChildProcess | null = null;
  private runningInfo: RunningBackendInfo | null = null;
  private startingPromise: Promise<RunningBackendInfo> | null = null;
  private stopping = false;
  private recentLogs: string[] = [];

  constructor(options: BackendManagerOptions) {
    this.options = options;
  }

  getInfo(): RunningBackendInfo | null {
    return this.runningInfo;
  }

  isRunning(): boolean {
    return Boolean(this.child && !this.child.killed && this.child.exitCode === null && this.runningInfo);
  }

  private pushLog(line: string): void {
    const cleaned = line.trim();
    if (!cleaned) return;
    this.recentLogs.push(cleaned);
    if (this.recentLogs.length > 50) {
      this.recentLogs.shift();
    }
  }

  async start(): Promise<RunningBackendInfo> {
    if (this.isRunning() && this.runningInfo) {
      return this.runningInfo;
    }
    if (this.startingPromise) {
      return this.startingPromise;
    }

    this.stopping = false;
    this.recentLogs = [];
    this.startingPromise = this.spawnAndWaitForHealth();
    try {
      const info = await this.startingPromise;
      this.runningInfo = info;
      return info;
    } finally {
      this.startingPromise = null;
    }
  }

  private async spawnAndWaitForHealth(): Promise<RunningBackendInfo> {
    const spec = resolveBackendLaunchSpec(this.options);
    const startupTimeoutMs = this.options.startupTimeoutMs ?? 20_000;

    const child = spawn(spec.command, spec.args, {
      cwd: spec.cwd,
      env: spec.env,
      shell: false,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    if (!child.pid) {
      throw new Error('Failed to spawn Express backend child process.');
    }

    this.child = child;
    const pid = child.pid;

    let discoveredUrl: string | null = null;
    let discoveredHost = this.options.host || '127.0.0.1';
    let discoveredPort = this.options.port && this.options.port > 0 ? this.options.port : 0;
    let earlyExitError: Error | null = null;

    const handleStdoutChunk = (chunk: Buffer) => {
      const text = chunk.toString('utf-8');
      for (const line of text.split(/\r?\n/)) {
        this.pushLog(line);
        const markerIdx = line.indexOf('THREADS_BACKEND_READY ');
        if (markerIdx >= 0) {
          const jsonPart = line.slice(markerIdx + 'THREADS_BACKEND_READY '.length).trim();
          try {
            const payload = JSON.parse(jsonPart) as {host?: string; port?: number; url?: string};
            if (typeof payload.port === 'number' && payload.port > 0) {
              discoveredPort = payload.port;
              discoveredHost = payload.host || discoveredHost;
              discoveredUrl = payload.url || `http://${discoveredHost}:${discoveredPort}`;
            }
          } catch {
            // Ignore malformed line and rely on fixed port or subsequent line
          }
        }
      }
    };

    child.stdout?.on('data', handleStdoutChunk);
    child.stderr?.on('data', (chunk: Buffer) => {
      for (const line of chunk.toString('utf-8').split(/\r?\n/)) {
        this.pushLog(`[stderr] ${line}`);
      }
    });

    child.once('exit', (code, signal) => {
      const wasExpected = this.stopping;
      this.child = null;
      this.runningInfo = null;
      if (!wasExpected) {
        const tail = this.recentLogs.slice(-10).join('\n');
        earlyExitError = new Error(
          `Backend server exited unexpectedly (code=${code}, signal=${signal}).${tail ? `\n${tail}` : ''}`
        );
      }
    });

    const deadline = Date.now() + startupTimeoutMs;
    while (Date.now() < deadline) {
      if (earlyExitError) {
        throw earlyExitError;
      }

      const candidateUrl =
        discoveredUrl || (discoveredPort > 0 ? `http://${discoveredHost}:${discoveredPort}` : null);
      if (candidateUrl) {
        const health = await probeHealthEndpoint(`${candidateUrl}/api/health`, 1000);
        if (health.ok) {
          return {
            pid,
            host: health.host || discoveredHost,
            port: health.port || discoveredPort,
            url: candidateUrl,
            mode: spec.mode,
          };
        }
      }

      await new Promise((r) => setTimeout(r, 80));
    }

    await this.stop();
    const tail = this.recentLogs.slice(-10).join('\n');
    throw new Error(
      `Timed out after ${startupTimeoutMs}ms waiting for Express backend /api/health.${tail ? `\n${tail}` : ''}`
    );
  }

  async stop(): Promise<void> {
    this.stopping = true;
    const child = this.child;
    if (!child) {
      this.runningInfo = null;
      return;
    }

    const pid = child.pid;
    const platform = this.options.platform ?? process.platform;

    if (child.exitCode !== null || child.killed) {
      this.child = null;
      this.runningInfo = null;
      return;
    }

    await new Promise<void>((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        this.child = null;
        this.runningInfo = null;
        resolve();
      };

      child.once('exit', finish);

      try {
        child.kill('SIGTERM');
      } catch {
        // Ignore if already exiting
      }

      const forceTimer = setTimeout(async () => {
        if (settled) return;
        try {
          if (platform === 'win32' && pid) {
            await execFileAsync('taskkill', ['/PID', String(pid), '/T', '/F'], {
              windowsHide: true,
              timeout: 4000,
            });
          } else {
            child.kill('SIGKILL');
          }
        } catch {
          // Process already exited
        } finally {
          setTimeout(finish, 100);
        }
      }, 1500);

      forceTimer.unref();
    });
  }
}
