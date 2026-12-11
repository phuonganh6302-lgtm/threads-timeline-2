import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {buildChildProcessEnv, detectFfmpegTools, resolvePythonRuntime} from './runtimeEnv.ts';
import {createApp} from './server.ts';

function redactSensitivePath(raw: string): string {
  const home = os.homedir();
  const tmp = os.tmpdir();
  let sanitized = raw;
  if (tmp) {
    sanitized = sanitized.split(tmp).join('<TMP>');
  }
  if (home) {
    sanitized = sanitized.split(home).join('<HOME>');
  }
  return sanitized.replace(/([A-Za-z]:\\Users\\)[^\\/]+/gi, '$1<USER>').replace(/\/home\/[^/]+/g, '/home/<USER>');
}

function assertHttpStatus(
  res: {status: number; body: string; data: any},
  expectedStatus: number,
  endpoint: string,
  relevantPaths: Record<string, string> = {}
): void {
  if (res.status === expectedStatus) return;
  const formattedPaths = Object.entries(relevantPaths)
    .map(([label, p]) => `${label}=${redactSensitivePath(p)}`)
    .join(', ');
  const redactedBody = redactSensitivePath(res.body);
  assert.fail(
    [
      `HTTP assertion failed for ${endpoint}`,
      `Expected status: ${expectedStatus}`,
      `Actual status: ${res.status}`,
      formattedPaths ? `Paths: ${formattedPaths}` : '',
      `Response body: ${redactedBody}`,
    ]
      .filter(Boolean)
      .join('\n')
  );
}

function requestJson(
  url: string,
  method: 'GET' | 'POST',
  payload?: unknown
): Promise<{status: number; headers: http.IncomingHttpHeaders; body: string; data: any}> {
  return new Promise((resolve, reject) => {
    const parsed = new URL(url);
    const bodyText = payload !== undefined ? JSON.stringify(payload) : undefined;
    const req = http.request(
      {
        hostname: parsed.hostname,
        port: Number(parsed.port),
        path: parsed.pathname + parsed.search,
        method,
        headers:
          bodyText !== undefined
            ? {
                'Content-Type': 'application/json',
                'Content-Length': Buffer.byteLength(bodyText),
              }
            : {},
      },
      (res) => {
        let body = '';
        res.setEncoding('utf-8');
        res.on('data', (chunk) => {
          body += chunk;
        });
        res.on('end', () => {
          let data: unknown = null;
          try {
            data = JSON.parse(body);
          } catch {
            data = null;
          }
          resolve({
            status: res.statusCode ?? 0,
            headers: res.headers,
            body,
            data,
          });
        });
      }
    );
    req.on('error', reject);
    if (bodyText !== undefined) req.write(bodyText);
    req.end();
  });
}

function requestRaw(url: string): Promise<{status: number; contentType: string; bytes: Buffer}> {
  return new Promise((resolve, reject) => {
    http
      .get(url, (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c) => chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c)));
        res.on('end', () => {
          resolve({
            status: res.statusCode ?? 0,
            contentType: String(res.headers['content-type'] || ''),
            bytes: Buffer.concat(chunks),
          });
        });
      })
      .on('error', reject);
  });
}

function createSolidPng(ffmpegBin: string, outPath: string, color: string): void {
  execFileSync(
    ffmpegBin,
    [
      '-y',
      '-f',
      'lavfi',
      '-i',
      `color=c=${color}:s=1080x1920:d=1`,
      '-frames:v',
      '1',
      outPath,
    ],
    {stdio: 'ignore', windowsHide: true}
  );
}

function createAudioFile(ffmpegBin: string, outPath: string, seconds: number, freqHz = 440): void {
  execFileSync(
    ffmpegBin,
    [
      '-y',
      '-f',
      'lavfi',
      '-i',
      `sine=frequency=${freqHz}:sample_rate=48000:duration=${seconds}`,
      '-ac',
      '2',
      outPath,
    ],
    {stdio: 'ignore', windowsHide: true}
  );
}

function createVideoFile(
  ffmpegBin: string,
  outPath: string,
  seconds: number,
  color: string,
  withAudio = true
): void {
  const args = [
    '-y',
    '-f',
    'lavfi',
    '-i',
    `color=c=${color}:s=1080x1920:r=30:d=${seconds}`,
  ];
  if (withAudio) {
    args.push('-f', 'lavfi', '-i', `sine=frequency=660:sample_rate=48000:duration=${seconds}`);
  }
  args.push('-c:v', 'libx264', '-pix_fmt', 'yuv420p');
  if (withAudio) {
    args.push('-c:a', 'aac', '-ac', '2', '-ar', '48000', '-shortest');
  }
  args.push(outPath);
  execFileSync(ffmpegBin, args, {stdio: 'ignore', windowsHide: true});
}

function decodeXmlPathurlToDisk(pathurl: string): string {
  const rawUrl = new URL(pathurl);
  let decoded = decodeURIComponent(rawUrl.pathname);
  if (/^\/[A-Za-z]:\//.test(decoded)) {
    decoded = decoded.slice(1).replace(/\//g, '\\');
  }
  return decoded;
}

test('Phase 3.3 Production Workflow: Threads scan, Background V1 (10s handles), Music A6 (real D), persistent export & verification', async () => {
  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'ttb-p33-'));
  const distDir = path.join(process.cwd(), 'dist');
  const hadDist = fs.existsSync(distDir);
  if (!hadDist) {
    fs.mkdirSync(distDir, {recursive: true});
    fs.writeFileSync(path.join(distDir, 'index.html'), '<!doctype html><html></html>', 'utf-8');
  }

  const runtimeConfigPath = path.join(tmpRoot, 'runtime_config.json');
  const serverInstance = await createApp({
    port: 0,
    nodeEnv: 'production',
    runtimeConfigPath,
  });

  const toolsStatus = await detectFfmpegTools({rootDir: process.cwd(), configPath: runtimeConfigPath});
  assert.equal(toolsStatus.ok, true, toolsStatus.error || 'FFmpeg/FFprobe must be available for workflow tests');
  const ffmpegBin = toolsStatus.ffmpeg.command || 'ffmpeg';

  const pythonStatus = await resolvePythonRuntime({rootDir: process.cwd(), configPath: runtimeConfigPath});
  assert.equal(pythonStatus.ok, true, pythonStatus.error || 'Python 3.10+ must be available for workflow tests');

  try {
    const baseUrl = serverInstance.url;

    // 1. Build realistic project directories outside the workspace with spaces, Vietnamese, &, #, ()
    const threadsDir = path.join(tmpRoot, 'Threads Bài #1 & 2 (Test)');
    const bgDir = path.join(tmpRoot, 'Background Gameplay & Loop (30fps)');
    const bgTooShortOnlyDir = path.join(tmpRoot, 'Background Too Short Only');
    const musicLibDir = path.join(tmpRoot, 'Music Library (Main)');
    const musicCatA = path.join(musicLibDir, 'Lofi & Chill');
    const musicCatB = path.join(musicLibDir, 'Energetic #2');
    const extraDir = path.join(tmpRoot, 'Extra SFX & Memes (V3)');
    const exportDir = path.join(tmpRoot, 'Export & Output #1 (Final)');
    fs.mkdirSync(threadsDir, {recursive: true});
    fs.mkdirSync(bgDir, {recursive: true});
    fs.mkdirSync(bgTooShortOnlyDir, {recursive: true});
    fs.mkdirSync(musicCatA, {recursive: true});
    fs.mkdirSync(musicCatB, {recursive: true});
    fs.mkdirSync(extraDir, {recursive: true});
    fs.mkdirSync(exportDir, {recursive: true});

    // Item 1 (exact stem): 01_intro -> 1.5s VO
    createSolidPng(ffmpegBin, path.join(threadsDir, '01_intro.png'), 'blue');
    createAudioFile(ffmpegBin, path.join(threadsDir, '01_intro.mp3'), 1.5, 440);

    // Item 2 (role-stripped stem + Vietnamese): thread_02_bài đăng & #1.png + vo_02_bài đăng & #1.mp3 -> 2.0s VO
    createSolidPng(ffmpegBin, path.join(threadsDir, 'thread_02_bài đăng & #1.png'), 'green');
    createAudioFile(ffmpegBin, path.join(threadsDir, 'vo_02_bài đăng & #1.mp3'), 2.0, 520);

    // Item 10 (natural sort after 2, leading numeric index fallback): thread_10_caption.png + vo_10_narration.wav -> 1.2s VO
    createSolidPng(ffmpegBin, path.join(threadsDir, 'thread_10_caption.png'), 'purple');
    createAudioFile(ffmpegBin, path.join(threadsDir, 'vo_10_narration.wav'), 1.2, 600);

    // Unmatched image, unmatched VO, corrupt image
    createSolidPng(ffmpegBin, path.join(threadsDir, 'orphan_extra.png'), 'red');
    createAudioFile(ffmpegBin, path.join(threadsDir, 'orphan_vo.wav'), 0.8, 330);
    fs.writeFileSync(path.join(threadsDir, 'thread_99_bad.png'), 'not-a-valid-png');
    createAudioFile(ffmpegBin, path.join(threadsDir, 'vo_99_bad.mp3'), 1.0, 350);

    // Subfolder-per-item fallback check in its own root
    const subfolderThreadsDir = path.join(tmpRoot, 'Threads Subfolders');
    const sub1 = path.join(subfolderThreadsDir, '01_First Post');
    const sub2 = path.join(subfolderThreadsDir, '02_Second Post');
    fs.mkdirSync(sub1, {recursive: true});
    fs.mkdirSync(sub2, {recursive: true});
    createSolidPng(ffmpegBin, path.join(sub1, 'card.png'), 'teal');
    createAudioFile(ffmpegBin, path.join(sub1, 'voice.wav'), 1.0, 410);
    createSolidPng(ffmpegBin, path.join(sub2, 'photo.jpg'), 'navy');
    createAudioFile(ffmpegBin, path.join(sub2, 'narration.mp3'), 1.0, 420);

    // Pop SFX (single audio file) & Meme video (with audio)
    const popSfxPath = path.join(extraDir, 'Hollow Pop & Snap (01).wav');
    createAudioFile(ffmpegBin, popSfxPath, 0.4, 880);
    const memeVideoPath = path.join(extraDir, 'Reaction Meme #1 (Laugh).mp4');
    createVideoFile(ffmpegBin, memeVideoPath, 2.5, 'orange', true);

    // Gameplay Background candidates: at 30fps, D ~ 5s..6s (~150-180f) + 2*10s handles (600f) => need >= ~760f (25.3s)
    const shortBgPath = path.join(bgDir, '01_too_short_bg.mp4');
    const longBgPath = path.join(bgDir, '02_eligible_gameplay & loop.mp4');
    createVideoFile(ffmpegBin, shortBgPath, 10.0, 'gray', false);
    createVideoFile(ffmpegBin, longBgPath, 28.0, 'darkblue', false);
    createVideoFile(ffmpegBin, path.join(bgTooShortOnlyDir, 'short_only.mp4'), 12.0, 'gray', false);

    // Music tracks:
    // - 3.0s track (90f @ 30fps): eligible when D=60f, TOO SHORT when real D >= 120f
    // - 10.0s track (300f @ 30fps): eligible when real D ~ 170f
    const shortTrackPath = path.join(musicCatA, 'Short Loop 3s.mp3');
    const longTrackPath = path.join(musicCatA, 'Chill Beat & Vibe (10s).mp3');
    const catBTrackPath = path.join(musicCatB, 'Upbeat #2 (10s).wav');
    createAudioFile(ffmpegBin, shortTrackPath, 3.0, 260);
    createAudioFile(ffmpegBin, longTrackPath, 10.0, 320);
    createAudioFile(ffmpegBin, catBTrackPath, 10.0, 380);

    // Load baseline settings from /api/state
    const stateRes = await requestJson(`${baseUrl}/api/state`, 'GET');
    assertHttpStatus(stateRes, 200, 'GET /api/state');
    const baseSettings = stateRes.data.settings;

    // 2. Test Threads Folder scan + natural sort + pairing + invalid/unmatched reporting
    const scanRes = await requestJson(`${baseUrl}/api/threads/scan`, 'POST', {
      folder: threadsDir,
      sequence: baseSettings.sequence,
    });
    assertHttpStatus(scanRes, 200, 'POST /api/threads/scan', {threadsDir});
    assert.equal(scanRes.data.exists, true);
    assert.equal(scanRes.data.matched_count, 4);
    assert.equal(scanRes.data.valid_item_count, 3);
    assert.equal(scanRes.data.unmatched_images.length, 1);
    assert.equal(scanRes.data.unmatched_images[0].name, 'orphan_extra.png');
    assert.equal(scanRes.data.unmatched_voiceovers.length, 1);
    assert.equal(scanRes.data.unmatched_voiceovers[0].name, 'orphan_vo.wav');
    assert.ok(scanRes.data.invalid_files.some((f: any) => f.name === 'thread_99_bad.png'));

    const validScanned = scanRes.data.items.filter((it: any) => it.valid);
    assert.deepEqual(
      validScanned.map((it: any) => it.image_name),
      ['01_intro.png', 'thread_02_bài đăng & #1.png', 'thread_10_caption.png']
    );
    assert.equal(validScanned[0].match_rule, 'exact_stem');
    assert.equal(validScanned[1].match_rule, 'normalized_stem');
    assert.equal(validScanned[2].match_rule, 'numeric_index');

    // Verify subfolder-per-item fallback
    const subScanRes = await requestJson(`${baseUrl}/api/threads/scan`, 'POST', {
      folder: subfolderThreadsDir,
      sequence: baseSettings.sequence,
    });
    assertHttpStatus(subScanRes, 200, 'POST /api/threads/scan (subfolder)', {subfolderThreadsDir});
    assert.equal(subScanRes.data.valid_item_count, 2);
    assert.equal(subScanRes.data.items[0].match_rule, 'subfolder_pair');

    // 3. Build active manifest from scanned items, attach Meme on item 2, select Pop SFX
    const activeManifest = {
      pop_audio: popSfxPath,
      items: validScanned.map((it: any, idx: number) => ({
        id: it.id,
        description: it.description,
        image: it.image,
        voiceover: it.voiceover,
        meme: idx === 1 ? memeVideoPath : null,
        meme_enabled: idx === 1,
        meme_duration_seconds: 1.5,
        meme_audio_enabled: true,
      })),
    };

    // Enable Background V1 & Music A6 even BEFORE selecting song to verify live /api/plan/preview still returns real D!
    const incompleteOptionalSettings = {
      ...baseSettings,
      background: {
        ...baseSettings.background,
        enabled: true,
        folder: bgDir,
        handle_seconds: 10.0,
        seed: 7,
      },
      music: {
        ...baseSettings.music,
        enabled: true,
        library_folder: musicLibDir,
        category: 'Lofi & Chill',
        song: null,
        selection_mode: 'manual',
        gain_db: -14.0,
      },
    };

    const previewRes = await requestJson(`${baseUrl}/api/plan/preview`, 'POST', {
      settings: incompleteOptionalSettings,
      manifest: activeManifest,
      urlHost: 'localhost',
    });
    assertHttpStatus(previewRes, 200, 'POST /api/plan/preview', {bgDir, musicLibDir});
    assert.equal(previewRes.data.ok, true);
    const realD = previewRes.data.total_frames as number;
    const itemSums = previewRes.data.item_summaries as Array<{
      image_frames: number;
      vo_raw_frames: number;
      vo_trimmed_frames: number;
      vo_frames: number;
      meme_frames: number;
    }>;
    const summedItemFrames = itemSums.reduce((acc, it) => acc + it.image_frames, 0);
    assert.ok(realD > 150 && realD < 220);
    assert.equal(realD, summedItemFrames, `Expected total_frames D (${realD}) == sum of item image durations (${summedItemFrames})`);
    assert.equal(itemSums[1].vo_trimmed_frames, 15);
    assert.equal(itemSums[1].vo_frames, itemSums[1].vo_raw_frames - 15);
    assert.equal(itemSums[1].meme_frames, 45);
    assert.equal(itemSums[1].image_frames, itemSums[1].vo_frames + itemSums[1].meme_frames);
    // V7 must be completely empty
    assert.equal(previewRes.data.summary.videoTracks[6].clips.length, 0);
    // V2 clip diskPath must be populated for Clip Inspector external preview
    assert.equal(previewRes.data.summary.videoTracks[1].clips[0].diskPath, validScanned[0].image);

    // 4. Background V1 Scan using real D + locked 10s handles
    const bgScanRes = await requestJson(`${baseUrl}/api/background/scan`, 'POST', {
      folder: bgDir,
      requiredFrames: realD,
      handleSeconds: 10.0,
      settings: baseSettings,
    });
    assertHttpStatus(bgScanRes, 200, 'POST /api/background/scan', {bgDir});
    assert.equal(bgScanRes.data.exists, true);
    assert.equal(bgScanRes.data.handle_seconds, 10.0);
    assert.equal(bgScanRes.data.handle_frames, 300);
    assert.equal(bgScanRes.data.required_content_frames, realD);
    assert.equal(bgScanRes.data.required_window_frames, realD + 600);
    assert.equal(bgScanRes.data.eligible_count, 1);
    assert.equal(bgScanRes.data.too_short_count, 1);

    // 5. Music Library Scan using real D (shows 3.0s song fails D=171f but passes D=60f, and categories are discovered dynamically)
    const musicScanRealD = await requestJson(
      `${baseUrl}/api/music/scan?libraryDir=${encodeURIComponent(musicLibDir)}&category=${encodeURIComponent('Lofi & Chill')}&requiredFrames=${realD}&fpsNum=30&fpsDen=1`,
      'GET'
    );
    assertHttpStatus(musicScanRealD, 200, 'GET /api/music/scan (realD)', {musicLibDir});
    assert.equal(musicScanRealD.data.exists, true);
    assert.deepEqual(musicScanRealD.data.categories, ['Energetic #2', 'Lofi & Chill']);
    const lofiScan = musicScanRealD.data.scanned.find((s: any) => s.name === 'Lofi & Chill');
    assert.equal(lofiScan.eligible_count, 1);
    assert.equal(lofiScan.too_short_count, 1);

    const musicScanSmallD = await requestJson(
      `${baseUrl}/api/music/scan?libraryDir=${encodeURIComponent(musicLibDir)}&category=${encodeURIComponent('Lofi & Chill')}&requiredFrames=60&fpsNum=30&fpsDen=1`,
      'GET'
    );
    assertHttpStatus(musicScanSmallD, 200, 'GET /api/music/scan (smallD)', {musicLibDir});
    const lofiSmallD = musicScanSmallD.data.scanned.find((s: any) => s.name === 'Lofi & Chill');
    assert.equal(lofiSmallD.eligible_count, 2);

    // 6. Full Generate & Export to persistent outputPath with Background V1 + Music A6 + Meme WAV extraction
    const finalSettings = {
      ...incompleteOptionalSettings,
      music: {
        ...incompleteOptionalSettings.music,
        song: 'Chill Beat & Vibe (10s).mp3',
      },
    };
    const persistentXmlTarget = path.join(exportDir, 'Threads_Production (Final).xml');
    const genRes = await requestJson(`${baseUrl}/api/generate`, 'POST', {
      settings: finalSettings,
      manifest: activeManifest,
      memeAudioMode: 'wav_fallback',
      urlHost: 'localhost',
      outputPath: persistentXmlTarget,
    });
    assertHttpStatus(genRes, 200, 'POST /api/generate', {persistentXmlTarget});
    assert.equal(genRes.data.ok, true);
    assert.equal(genRes.data.outputPath, persistentXmlTarget);
    assert.ok(fs.existsSync(persistentXmlTarget), 'Persistent XML must exist on disk');
    assert.equal(genRes.data.mediaCheck.all_files_online, true);
    assert.equal(genRes.data.derivedWavs.length, 1);

    const expectedDerivedWav = path.join(
      exportDir,
      'derived_audio',
      'Threads_Production (Final)',
      genRes.data.derivedWavs[0]
    );
    assert.ok(
      fs.existsSync(expectedDerivedWav),
      `Derived WAV must remain persistently on disk at ${expectedDerivedWav}`
    );

    // Inspect exported XML directly: every <pathurl> must exist on disk (zero temp paths!), V1 preserves 10s handles, A6 spans [0, D), V7 empty
    const xmlText = fs.readFileSync(persistentXmlTarget, 'utf-8');
    assert.equal(xmlText.includes('xmeml-gen-'), false, 'Exported XML must never reference ephemeral xmeml-gen-* tmpdir');
    assert.ok(xmlText.includes('derived_audio'), 'Exported XML must reference persistent derived_audio folder');
    const pathurlMatches = [...xmlText.matchAll(/<pathurl>([^<]+)<\/pathurl>/g)].map((m) => m[1]);
    assert.ok(pathurlMatches.length >= 6);
    for (const pu of pathurlMatches) {
      const unescaped = pu.replace(/&amp;/g, '&');
      const diskFile = decodeXmlPathurlToDisk(unescaped);
      assert.ok(fs.existsSync(diskFile), `XML <pathurl> offline on disk: ${diskFile}`);
    }

    const v1Clips = genRes.data.summary.videoTracks[0].clips;
    assert.equal(v1Clips.length, 1);
    assert.equal(v1Clips[0].start, 0);
    assert.equal(v1Clips[0].end, realD);
    assert.ok(
      v1Clips[0].inFrame >= 300,
      `V1 must keep >=10s (300f) leading handle, got inFrame=${v1Clips[0].inFrame}`
    );

    const a6Clips = genRes.data.summary.audioTracks[5].clips;
    assert.equal(a6Clips.length, 1);
    assert.equal(a6Clips[0].start, 0);
    assert.equal(a6Clips[0].end, realD);

    // V7 must remain completely empty (manual watermark only)
    assert.equal(genRes.data.summary.videoTracks[6].clips.length, 0);

    // Official prototype.py --validate on exported persistent XML (uses resolved cross-platform Python, never hardcoded 'python3')
    execFileSync(
      pythonStatus.command!,
      [
        ...pythonStatus.prefixArgs,
        path.join(process.cwd(), 'prototype.py'),
        '--validate',
        persistentXmlTarget,
        '--dtd',
        path.join(process.cwd(), 'xmeml_v5.dtd'),
      ],
      {
        cwd: process.cwd(),
        env: buildChildProcessEnv(process.env, toolsStatus),
        stdio: 'pipe',
        windowsHide: true,
      }
    );

    // 7. Test /api/media-preview serves external scanned assets & blocks disallowed extensions
    const previewImgRes = await requestRaw(
      `${baseUrl}/api/media-preview?path=${encodeURIComponent(validScanned[1].image)}`
    );
    assert.equal(previewImgRes.status, 200);
    assert.ok(previewImgRes.bytes.length > 100);

    const previewPopRes = await requestRaw(
      `${baseUrl}/api/media-preview?path=${encodeURIComponent(popSfxPath)}`
    );
    assert.equal(previewPopRes.status, 200);

    const badExtFile = path.join(tmpRoot, 'notes.txt');
    fs.writeFileSync(badExtFile, 'secret');
    const blockedPreview = await requestRaw(
      `${baseUrl}/api/media-preview?path=${encodeURIComponent(badExtFile)}`
    );
    assert.equal(blockedPreview.status, 403);

    // 8. Failure paths: missing file, too-short background folder, too-short music track
    const missingManifest = JSON.parse(JSON.stringify(activeManifest));
    missingManifest.items[0].voiceover = path.join(threadsDir, 'does_not_exist.mp3');
    const missingGen = await requestJson(`${baseUrl}/api/generate`, 'POST', {
      settings: baseSettings,
      manifest: missingManifest,
      outputPath: path.join(exportDir, 'ShouldNotSucceed1.xml'),
    });
    assert.notEqual(missingGen.status, 200);
    assert.equal(fs.existsSync(path.join(exportDir, 'ShouldNotSucceed1.xml')), false);

    const shortBgGen = await requestJson(`${baseUrl}/api/generate`, 'POST', {
      settings: {
        ...baseSettings,
        background: {
          ...baseSettings.background,
          enabled: true,
          folder: bgTooShortOnlyDir,
          handle_seconds: 10.0,
        },
      },
      manifest: activeManifest,
      outputPath: path.join(exportDir, 'ShouldNotSucceed2.xml'),
    });
    assert.notEqual(shortBgGen.status, 200);

    const shortMusicGen = await requestJson(`${baseUrl}/api/generate`, 'POST', {
      settings: {
        ...baseSettings,
        music: {
          ...baseSettings.music,
          enabled: true,
          library_folder: musicLibDir,
          category: 'Lofi & Chill',
          song: 'Short Loop 3s.mp3',
          selection_mode: 'manual',
        },
      },
      manifest: activeManifest,
      outputPath: path.join(exportDir, 'ShouldNotSucceed3.xml'),
    });
    assert.notEqual(shortMusicGen.status, 200);
  } finally {
    await serverInstance.close();
    fs.rmSync(tmpRoot, {recursive: true, force: true});
    if (!hadDist) {
      fs.rmSync(distDir, {recursive: true, force: true});
    }
  }
});

test('BUG B Regression: UTF-8 Python stdio (Vietnamese đ/ă/ị), child process UTF-8 env, and Windows drive pathurl decoding', async () => {
  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'ttb-bugb-utf8-'));
  try {
    // 1. Verify buildChildProcessEnv enforces UTF-8 mode for spawned Python workers on Windows
    const childEnv = buildChildProcessEnv(
      {PATH: ''},
      {
        ok: false,
        ffmpeg: {tool: 'ffmpeg', ok: false, attempts: []},
        ffprobe: {tool: 'ffprobe', ok: false, attempts: []},
      }
    );
    assert.equal(childEnv.PYTHONUTF8, '1');
    assert.equal(childEnv.PYTHONIOENCODING, 'utf-8');

    // 2. Verify Windows drive file:// URL decoding converts /C:/... cleanly without keeping leading slash
    assert.equal(
      decodeXmlPathurlToDisk('file://localhost/C:/Users/Test/Threads%20B%C3%A0i%20%231/image%20%26%202.png'),
      'C:\\Users\\Test\\Threads Bài #1\\image & 2.png'
    );
    assert.equal(
      decodeXmlPathurlToDisk('file:///tmp/Threads%20B%C3%A0i%20%231/image.png'),
      '/tmp/Threads Bài #1/image.png'
    );

    // 3. Verify workflow_scanner.py --scan-threads succeeds even if caller had cp1252 PYTHONIOENCODING & PYTHONUTF8=0
    const tools = await detectFfmpegTools({rootDir: process.cwd()});
    const python = await resolvePythonRuntime({rootDir: process.cwd()});
    assert.equal(tools.ok, true);
    assert.equal(python.ok, true);

    const threadsDir = path.join(tmpRoot, 'Chủ đề Bài đăng #1 & (Đặc biệt)');
    fs.mkdirSync(threadsDir, {recursive: true});
    createSolidPng(tools.ffmpeg.command || 'ffmpeg', path.join(threadsDir, 'thread_01_đăng_bài.png'), 'red');
    createAudioFile(tools.ffmpeg.command || 'ffmpeg', path.join(threadsDir, 'vo_01_đăng_bài.mp3'), 1.0, 440);

    const simulatedWindowsLegacyEnv: NodeJS.ProcessEnv = {
      ...buildChildProcessEnv(process.env, tools),
      PYTHONUTF8: '0',
      PYTHONIOENCODING: 'cp1252',
    };

    const stdout = execFileSync(
      python.command!,
      [
        ...python.prefixArgs,
        path.join(process.cwd(), 'workflow_scanner.py'),
        '--scan-threads',
        threadsDir,
        '--settings',
        path.join(process.cwd(), 'settings.json'),
      ],
      {
        cwd: process.cwd(),
        env: simulatedWindowsLegacyEnv,
        encoding: 'utf-8',
        windowsHide: true,
      }
    );
    const parsed = JSON.parse(stdout) as {exists: boolean; valid_item_count: number; items: Array<{image_name: string}>};
    assert.equal(parsed.exists, true);
    assert.equal(parsed.valid_item_count, 1);
    assert.equal(parsed.items[0].image_name, 'thread_01_đăng_bài.png');
  } finally {
    fs.rmSync(tmpRoot, {recursive: true, force: true});
  }
});
