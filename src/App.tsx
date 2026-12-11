import {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Code2,
  Download,
  ExternalLink,
  FileAudio,
  Film,
  FlaskConical,
  FolderOpen,
  FolderSearch,
  Layers,
  Monitor,
  Music,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Settings2,
  ShieldCheck,
  Trash2,
  Video,
  Volume2,
  VolumeX,
} from 'lucide-react';
import type {DesktopAppInfo, DesktopPreferences, DirectoryKind} from '../electron/desktopTypes.ts';

interface ManifestItem {
  id: string;
  description: string;
  image: string;
  voiceover: string;
  meme: string | null;
  meme_enabled: boolean;
  meme_duration_seconds: number;
  meme_audio_enabled: boolean;
}

interface ManifestData {
  pop_audio: string;
  items: ManifestItem[];
}

interface SettingsData {
  sequence: {
    name: string;
    width: number;
    height: number;
    fps_numerator: number;
    fps_denominator: number;
    drop_frame: boolean;
    audio_sample_rate: number;
    audio_depth: number;
    audio_channels: number;
    pixel_aspect_ratio: string;
    anamorphic: boolean;
    field_dominance: string;
    color_depth: number;
    start_timecode: string;
    start_frame: number;
  };
  timeline: {
    default_gap_seconds: number;
    default_still_duration_frames: number;
    keep_empty_tracks: boolean;
  };
  background?: {
    enabled: boolean;
    folder: string;
    handle_seconds: number;
    seed: number | null;
    supported_extensions: string[];
  };
  music?: {
    enabled: boolean;
    library_folder: string;
    category: string | null;
    song: string | null;
    selection_mode: 'manual' | 'random';
    seed: number | null;
    gain_db: number;
  };
  track_layout: {
    video_track_count: number;
    audio_track_count: number;
    video_tracks: Record<string, string>;
    audio_tracks: Record<string, string>;
  };
}

interface MusicTrackScanItem {
  filename: string;
  relative_path: string;
  path: string;
  category: string;
  valid: boolean;
  duration_seconds: number | null;
  source_total_frames: number | null;
  eligible_for_duration: boolean | null;
  audio_codec: string | null;
  audio_sample_rate: number | null;
  audio_channels: number | null;
  rejection_reason: string | null;
}

interface MusicScanResult {
  exists: boolean;
  library_root?: string;
  categories: string[];
  required_frames?: number | null;
  scanned: Array<{
    name: string;
    path: string;
    total_files: number;
    valid_count: number;
    eligible_count: number;
    invalid_count: number;
    too_short_count: number;
    tracks: MusicTrackScanItem[];
  }>;
  error?: string;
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
  diskPath?: string;
  mediaKind: 'video' | 'audio';
  trackIndex: number;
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

interface ReportsBundle {
  generation?: string;
  validation?: string;
  mediaReport?: string;
  memeAudioReport?: string;
  backgroundReport?: string;
  musicReport?: string;
}

interface ThreadsScannedItem {
  id: string;
  description: string;
  match_rule: string;
  image: string;
  image_name: string;
  image_width: number | null;
  image_height: number | null;
  voiceover: string;
  voiceover_name: string;
  voiceover_duration_seconds: number;
  voiceover_raw_frames: number;
  meme: string | null;
  meme_enabled: boolean;
  meme_duration_seconds: number;
  meme_audio_enabled: boolean;
  valid: boolean;
  error: string | null;
}

interface ThreadsScanResult {
  exists: boolean;
  folder?: string;
  matched_count?: number;
  valid_item_count?: number;
  items?: ThreadsScannedItem[];
  unmatched_images?: Array<{path: string; name: string}>;
  unmatched_voiceovers?: Array<{path: string; name: string}>;
  invalid_files?: Array<{path: string; name: string; reason: string}>;
  warnings?: string[];
  error?: string;
}

interface BackgroundCandidateItem {
  filename: string;
  path: string;
  valid: boolean;
  has_video: boolean;
  has_audio: boolean;
  duration_seconds: number | null;
  source_total_frames: number | null;
  eligible_for_duration: boolean | null;
  rejection_reason: string | null;
}

interface BackgroundScanResult {
  exists: boolean;
  folder?: string;
  handle_seconds?: number;
  handle_frames?: number;
  required_content_frames?: number | null;
  required_window_frames?: number | null;
  total_files?: number;
  valid_count?: number;
  eligible_count?: number;
  too_short_count?: number;
  invalid_count?: number;
  candidates?: BackgroundCandidateItem[];
  error?: string;
}

interface PlanItemSummary {
  id: string;
  start_frame: number;
  end_frame: number;
  vo_raw_frames: number;
  vo_trimmed_frames: number;
  vo_frames: number;
  meme_frames: number;
  meme_audio_mode: string;
  pop_start_frame: number | null;
  pop_frames: number;
  image_frames: number;
}

interface PlanPreviewResult {
  ok: boolean;
  total_frames?: number;
  total_seconds?: number;
  item_summaries?: PlanItemSummary[];
  preview_warnings?: string[];
  summary?: ParsedSequenceSummary;
  error?: string;
}

interface ExportVerificationInfo {
  outputPath: string;
  derivedAudioDir: string | null;
  derivedWavs: string[];
  mediaCheck?: {
    total_files: number;
    existing_files: number;
    missing_files: string[];
    all_files_online: boolean;
  };
}

type ActiveTab = 'manifest' | 'settings' | 'xml' | 'diagnostics';

const TRACK_COLORS: Record<string, string> = {
  'video-1': 'bg-sky-700/85 border-sky-400/70 text-sky-50',
  'video-2': 'bg-indigo-600/85 border-indigo-400/70 text-indigo-50',
  'video-3': 'bg-amber-600/85 border-amber-400/70 text-amber-50',
  'audio-1': 'bg-emerald-700/85 border-emerald-400/70 text-emerald-50',
  'audio-2': 'bg-rose-600/85 border-rose-400/70 text-rose-50',
  'audio-3': 'bg-cyan-700/85 border-cyan-400/70 text-cyan-50',
  'audio-6': 'bg-fuchsia-700/85 border-fuchsia-400/70 text-fuchsia-50',
};

function framesToTime(frames: number, fps: number): string {
  const safeFps = fps > 0 ? fps : 30;
  return `${(frames / safeFps).toFixed(2)}s`;
}

export default function App() {
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [validating, setValidating] = useState(false);
  const [runningTests, setRunningTests] = useState(false);

  const [settings, setSettings] = useState<SettingsData | null>(null);
  const [manifest, setManifest] = useState<ManifestData | null>(null);
  const [assets, setAssets] = useState<string[]>([]);
  const [xml, setXml] = useState('');
  const [xmlName, setXmlName] = useState('Threads_Timeline_Sample.xml');
  const [summary, setSummary] = useState<ParsedSequenceSummary | null>(null);
  const [ffprobeLog, setFfprobeLog] = useState<unknown[]>([]);

  const [memeAudioMode, setMemeAudioMode] = useState<'wav_fallback' | 'embedded'>('wav_fallback');
  const [urlHost, setUrlHost] = useState<'localhost' | ''>('localhost');

  const [activeTab, setActiveTab] = useState<ActiveTab>('manifest');
  const [selectedClip, setSelectedClip] = useState<ParsedClipItem | null>(null);
  const [reports, setReports] = useState<ReportsBundle>({});
  const [testOutput, setTestOutput] = useState<string>('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [musicScan, setMusicScan] = useState<MusicScanResult | null>(null);
  const [scanningMusic, setScanningMusic] = useState(false);

  const desktopBridge = typeof window !== 'undefined' ? window.desktopBridge : undefined;
  const isElectronApp = Boolean(desktopBridge?.isElectron);
  const [desktopInfo, setDesktopInfo] = useState<DesktopAppInfo | null>(null);
  const [desktopPrefs, setDesktopPrefs] = useState<DesktopPreferences>({});
  const [threadsFolder, setThreadsFolder] = useState('');
  const [backgroundFolder, setBackgroundFolder] = useState('');
  const [outputFolder, setOutputFolder] = useState('');
  const [outputXmlPath, setOutputXmlPath] = useState('');
  const [defaultExportDir, setDefaultExportDir] = useState('');

  const [threadsScan, setThreadsScan] = useState<ThreadsScanResult | null>(null);
  const [scanningThreads, setScanningThreads] = useState(false);
  const [backgroundScan, setBackgroundScan] = useState<BackgroundScanResult | null>(null);
  const [scanningBackground, setScanningBackground] = useState(false);

  const [liveContentFrames, setLiveContentFrames] = useState<number | null>(null);
  const [liveItemSummaries, setLiveItemSummaries] = useState<PlanItemSummary[]>([]);
  const [previewingPlan, setPreviewingPlan] = useState(false);
  const [previewWarnings, setPreviewWarnings] = useState<string[]>([]);
  const [exportInfo, setExportInfo] = useState<ExportVerificationInfo | null>(null);

  const planReqIdRef = useRef(0);
  const initialWorkspaceRef = useRef<{settings: SettingsData; manifest: ManifestData} | null>(null);
  const workspaceReadyRef = useRef(false);

  const scanMusicLibrary = useCallback(
    async (
      libraryDir: string,
      category?: string | null,
      requiredFrames?: number | null,
      fpsNum?: number,
      fpsDen?: number
    ) => {
      setScanningMusic(true);
      try {
        const params = new URLSearchParams();
        if (libraryDir.trim()) params.set('libraryDir', libraryDir.trim());
        if (category && category.trim()) params.set('category', category.trim());
        if (requiredFrames && requiredFrames > 0) {
          params.set('requiredFrames', String(Math.round(requiredFrames)));
        }
        if (fpsNum && fpsNum > 0) params.set('fpsNum', String(Math.round(fpsNum)));
        if (fpsDen && fpsDen > 0) params.set('fpsDen', String(Math.round(fpsDen)));
        const res = await fetch(`/api/music/scan?${params.toString()}`);
        const data = (await res.json()) as MusicScanResult;
        setMusicScan(data);
      } catch {
        setMusicScan({
          exists: false,
          categories: [],
          scanned: [],
          error: 'Failed to scan Music Library',
        });
      } finally {
        setScanningMusic(false);
      }
    },
    []
  );

  const scanBackgroundFolder = useCallback(
    async (
      folderPath: string,
      requiredFrames?: number | null,
      seqSettings?: SettingsData | null
    ) => {
      if (!folderPath.trim()) {
        setBackgroundScan(null);
        return;
      }
      setScanningBackground(true);
      try {
        const res = await fetch('/api/background/scan', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            folder: folderPath.trim(),
            requiredFrames: requiredFrames && requiredFrames > 0 ? requiredFrames : undefined,
            handleSeconds: seqSettings?.background?.handle_seconds ?? 10.0,
            settings: seqSettings ?? undefined,
          }),
        });
        const data = (await res.json()) as BackgroundScanResult;
        setBackgroundScan(data);
      } catch {
        setBackgroundScan({exists: false, error: 'Failed to scan Background folder'});
      } finally {
        setScanningBackground(false);
      }
    },
    []
  );

  const refreshLivePlan = useCallback(
    async (
      nextSettings: SettingsData,
      nextManifest: ManifestData,
      nextUrlHost: 'localhost' | '' = 'localhost'
    ): Promise<number | null> => {
      if (!nextManifest.items || nextManifest.items.length === 0) {
        setLiveContentFrames(null);
        setLiveItemSummaries([]);
        return null;
      }
      const reqId = ++planReqIdRef.current;
      setPreviewingPlan(true);
      try {
        const res = await fetch('/api/plan/preview', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            settings: nextSettings,
            manifest: nextManifest,
            urlHost: nextUrlHost,
          }),
        });
        const data = (await res.json()) as PlanPreviewResult;
        if (reqId !== planReqIdRef.current) return null;
        if (!res.ok || !data.ok) {
          setPreviewWarnings(data.error ? [data.error] : ['Live preview unavailable']);
          return null;
        }
        const computedD = typeof data.total_frames === 'number' ? data.total_frames : null;
        setLiveContentFrames(computedD);
        setLiveItemSummaries(Array.isArray(data.item_summaries) ? data.item_summaries : []);
        setPreviewWarnings(Array.isArray(data.preview_warnings) ? data.preview_warnings : []);
        if (data.summary) {
          setSummary(data.summary);
          setSelectedClip((prev) => {
            if (!data.summary) return null;
            const allClips = [
              ...data.summary.videoTracks.flatMap((t) => t.clips),
              ...data.summary.audioTracks.flatMap((t) => t.clips),
            ];
            if (prev) {
              const matched = allClips.find((c) => c.id === prev.id);
              if (matched) return matched;
            }
            return data.summary.videoTracks?.[1]?.clips?.[0] ?? allClips[0] ?? null;
          });
        }
        return computedD;
      } catch {
        return null;
      } finally {
        if (reqId === planReqIdRef.current) {
          setPreviewingPlan(false);
        }
      }
    },
    []
  );

  const scanThreadsFolder = useCallback(
    async (folderPath: string, activeSettings?: SettingsData | null) => {
      const cleaned = folderPath.trim();
      if (!cleaned) {
        setErrorMsg('Please enter or select a Threads folder path.');
        return;
      }
      setScanningThreads(true);
      setErrorMsg(null);
      try {
        const seq = activeSettings?.sequence ?? settings?.sequence;
        const res = await fetch('/api/threads/scan', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({folder: cleaned, sequence: seq}),
        });
        const data = (await res.json()) as ThreadsScanResult;
        setThreadsScan(data);
        if (!res.ok || !data.exists) {
          setErrorMsg(data.error || `Cannot scan Threads folder: ${cleaned}`);
          return;
        }
        const validItems = (data.items || []).filter((it) => it.valid);
        if (validItems.length === 0) {
          setErrorMsg(
            `Scanned '${cleaned}', but no valid image + voiceover pairs were found.`
          );
          return;
        }
        const nextManifest: ManifestData = {
          pop_audio: manifest?.pop_audio || 'test_assets/pop.wav',
          items: validItems.map((it) => ({
            id: it.id,
            description: it.description,
            image: it.image,
            voiceover: it.voiceover,
            meme: null,
            meme_enabled: false,
            meme_duration_seconds: 2.0,
            meme_audio_enabled: true,
          })),
        };
        setManifest(nextManifest);
        setStatusBanner(
          `Scanned ${cleaned}: paired ${validItems.length} valid Threads item(s). Previewing live timeline...`
        );
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : 'Failed to scan Threads folder');
      } finally {
        setScanningThreads(false);
      }
    },
    [manifest?.pop_audio, settings?.sequence]
  );

  useEffect(() => {
    fetch('/api/state')
      .then((r) => r.json())
      .then(async (data) => {
        if (data.error) {
          setErrorMsg(data.error);
          return;
        }
        const loadedSettings: SettingsData = data.settings;
        const loadedManifest: ManifestData = data.manifest;
        initialWorkspaceRef.current = {
          settings: JSON.parse(JSON.stringify(loadedSettings)),
          manifest: JSON.parse(JSON.stringify(loadedManifest)),
        };

        setSettings(loadedSettings);
        setManifest(loadedManifest);
        setXml(data.xml || '');
        setXmlName(data.xmlName || 'Threads_Timeline_Sample.xml');
        setSummary(data.summary || null);
        setFfprobeLog(Array.isArray(data.ffprobeLog) ? data.ffprobeLog : []);
        setAssets(Array.isArray(data.assets) ? data.assets : []);
        setDefaultExportDir(data.defaultExportDir || '');
        if (data.outputPath) {
          setOutputXmlPath(data.outputPath);
        }

        let effectiveBgFolder = loadedSettings?.background?.folder || '';
        let effectiveMusicLib = loadedSettings?.music?.library_folder || 'Music_Library';
        let effectiveSettings = loadedSettings;

        if (desktopBridge?.isElectron) {
          try {
            const [info, prefs] = await Promise.all([
              desktopBridge.getAppInfo(),
              desktopBridge.getPreferences(),
            ]);
            setDesktopInfo(info);
            setDesktopPrefs(prefs);
            if (prefs.recentThreadsFolder) setThreadsFolder(prefs.recentThreadsFolder);
            if (prefs.recentBackgroundFolder) {
              effectiveBgFolder = prefs.recentBackgroundFolder;
              effectiveSettings = {
                ...effectiveSettings,
                background: {
                  enabled: effectiveSettings.background?.enabled ?? false,
                  folder: effectiveBgFolder,
                  handle_seconds: effectiveSettings.background?.handle_seconds ?? 10.0,
                  seed: effectiveSettings.background?.seed ?? null,
                  supported_extensions:
                    effectiveSettings.background?.supported_extensions ?? [
                      '.mp4',
                      '.mov',
                      '.m4v',
                      '.mkv',
                      '.avi',
                      '.webm',
                    ],
                },
              };
            }
            if (prefs.recentMusicLibraryFolder) {
              effectiveMusicLib = prefs.recentMusicLibraryFolder;
              effectiveSettings = {
                ...effectiveSettings,
                music: {
                  ...(effectiveSettings.music ?? {
                    enabled: false,
                    library_folder: effectiveMusicLib,
                    category: null,
                    song: null,
                    selection_mode: 'manual',
                    seed: null,
                    gain_db: 0,
                  }),
                  library_folder: effectiveMusicLib,
                },
              };
            }
            if (prefs.recentOutputFolder) setOutputFolder(prefs.recentOutputFolder);
            if (prefs.lastSelectedOutputXml) setOutputXmlPath(prefs.lastSelectedOutputXml);
            setSettings(effectiveSettings);
          } catch {
            // Non-fatal if desktop preferences fail to load
          }
        }

        setBackgroundFolder(effectiveBgFolder);
        const firstV2 = data.summary?.videoTracks?.[1]?.clips?.[0] ?? null;
        setSelectedClip(firstV2);

        const realD = await refreshLivePlan(effectiveSettings, loadedManifest, 'localhost');
        const reqF = realD ?? data.summary?.duration ?? undefined;
        workspaceReadyRef.current = true;

        void scanMusicLibrary(
          effectiveMusicLib,
          effectiveSettings?.music?.category,
          reqF,
          effectiveSettings.sequence.fps_numerator,
          effectiveSettings.sequence.fps_denominator
        );
        if (effectiveBgFolder) {
          void scanBackgroundFolder(effectiveBgFolder, reqF, effectiveSettings);
        }
      })
      .catch((err) => {
        setErrorMsg(err instanceof Error ? err.message : 'Failed to load workspace');
      })
      .finally(() => setLoading(false));
  }, [refreshLivePlan, scanBackgroundFolder, scanMusicLibrary]);

  // Recompute live Content Timeline preview whenever manifest, settings, or urlHost change
  useEffect(() => {
    if (!workspaceReadyRef.current || !settings || !manifest) return;
    const timer = window.setTimeout(() => {
      void refreshLivePlan(settings, manifest, urlHost);
    }, 220);
    return () => window.clearTimeout(timer);
  }, [manifest, settings, urlHost, refreshLivePlan]);

  // Keep Music A6 & Background V1 eligibility synced to real Content Duration D + Sequence FPS
  const bgFolderSetting = settings?.background?.folder || backgroundFolder;
  const musicLibSetting = settings?.music?.library_folder || '';
  const musicCatSetting = settings?.music?.category || null;
  const seqFpsNum = settings?.sequence.fps_numerator || 30;
  const seqFpsDen = settings?.sequence.fps_denominator || 1;

  useEffect(() => {
    if (!workspaceReadyRef.current || !liveContentFrames || liveContentFrames <= 0) return;
    if (musicLibSetting.trim()) {
      void scanMusicLibrary(musicLibSetting, musicCatSetting, liveContentFrames, seqFpsNum, seqFpsDen);
    }
    if (bgFolderSetting.trim()) {
      void scanBackgroundFolder(bgFolderSetting, liveContentFrames, settings);
    }
  }, [
    liveContentFrames,
    seqFpsNum,
    seqFpsDen,
    musicLibSetting,
    musicCatSetting,
    bgFolderSetting,
    scanMusicLibrary,
    scanBackgroundFolder,
  ]);

  const fpsExact = useMemo(() => {
    if (!settings) return 30;
    return settings.sequence.fps_numerator / Math.max(1, settings.sequence.fps_denominator);
  }, [settings]);

  const handleGenerate = async (explicitOutputPath?: string) => {
    if (!settings || !manifest) return;
    setGenerating(true);
    setErrorMsg(null);
    setStatusBanner(null);
    try {
      const targetOutputPath = explicitOutputPath?.trim() || outputXmlPath.trim() || undefined;
      const targetOutputDir =
        !targetOutputPath && outputFolder.trim() ? outputFolder.trim() : undefined;

      const res = await fetch('/api/generate', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          settings,
          manifest,
          memeAudioMode,
          urlHost,
          outputPath: targetOutputPath,
          outputDir: targetOutputDir,
        }),
      });
      const data = await res.json();
      if (!res.ok || data.error) {
        setErrorMsg(data.error || 'Generation & verification failed');
        return;
      }
      setXml(data.xml);
      setXmlName(data.xmlName || 'Threads_Timeline_Generated.xml');
      if (data.outputPath) {
        setOutputXmlPath(data.outputPath);
        const parent = String(data.outputPath).replace(/[\\/][^\\/]+$/, '');
        if (parent && parent !== data.outputPath) {
          setOutputFolder(parent);
        }
        if (desktopBridge?.isElectron) {
          void desktopBridge.savePreferences({
            lastSelectedOutputXml: data.outputPath,
            recentOutputFolder: parent || undefined,
          });
        }
      }
      setExportInfo({
        outputPath: data.outputPath,
        derivedAudioDir: data.derivedAudioDir || null,
        derivedWavs: Array.isArray(data.derivedWavs) ? data.derivedWavs : [],
        mediaCheck: data.mediaCheck,
      });
      setSummary(data.summary);
      if (typeof data.summary?.duration === 'number') {
        setLiveContentFrames(data.summary.duration);
      }
      setFfprobeLog(Array.isArray(data.ffprobeLog) ? data.ffprobeLog : []);
      setReports(data.reports || {});
      setStatusBanner(data.reports?.generation || 'Generated and verified XMEML v5 timeline.');
      const firstClip = data.summary?.videoTracks?.[1]?.clips?.[0] ?? null;
      setSelectedClip(firstClip);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Request failed');
    } finally {
      setGenerating(false);
    }
  };

  const handleValidateXml = async () => {
    if (!xml.trim()) return;
    setValidating(true);
    setErrorMsg(null);
    setStatusBanner(null);
    try {
      const res = await fetch('/api/validate', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({xml}),
      });
      const data = await res.json();
      if (!res.ok || !data.valid) {
        setErrorMsg(data.error || 'Validation failed');
        return;
      }
      setSummary(data.summary);
      setReports((prev) => ({
        ...prev,
        validation: data.validation,
        mediaReport: data.mediaReport,
        memeAudioReport: data.memeAudioReport,
      }));
      setStatusBanner('Official Apple XMEML v5 DTD & Structural Validation passed.');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Validation request failed');
    } finally {
      setValidating(false);
    }
  };

  const handleRunTests = async () => {
    setRunningTests(true);
    setErrorMsg(null);
    setActiveTab('diagnostics');
    try {
      const res = await fetch('/api/run-tests', {method: 'POST'});
      const data = await res.json();
      setTestOutput(data.output || '');
      if (!data.ok) {
        setErrorMsg('Unit test suite reported failures. See diagnostics tab.');
      } else {
        setStatusBanner('All Python unit & integration tests passed.');
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to run tests');
    } finally {
      setRunningTests(false);
    }
  };

  const updateManifestItem = (index: number, patch: Partial<ManifestItem>) => {
    if (!manifest) return;
    const nextItems = manifest.items.map((item, idx) =>
      idx === index ? {...item, ...patch} : item
    );
    setManifest({...manifest, items: nextItems});
  };

  const handleAddManifestItem = () => {
    if (!manifest) return;
    const nextIdx = manifest.items.length + 1;
    const defaultImg = manifest.items[0]?.image || (imageAssets[0] ? `test_assets/${imageAssets[0]}` : '');
    const defaultVo =
      manifest.items[0]?.voiceover || (audioAssets[0] ? `test_assets/${audioAssets[0]}` : '');
    const newItem: ManifestItem = {
      id: `item_${String(nextIdx).padStart(2, '0')}`,
      description: `Added item ${nextIdx}`,
      image: defaultImg,
      voiceover: defaultVo,
      meme: null,
      meme_enabled: false,
      meme_duration_seconds: 2.0,
      meme_audio_enabled: true,
    };
    setManifest({...manifest, items: [...manifest.items, newItem]});
  };

  const handleMoveManifestItem = (index: number, direction: -1 | 1) => {
    if (!manifest) return;
    const target = index + direction;
    if (target < 0 || target >= manifest.items.length) return;
    const copy = [...manifest.items];
    const [moved] = copy.splice(index, 1);
    copy.splice(target, 0, moved);
    setManifest({...manifest, items: copy});
  };

  const handleRemoveManifestItem = (index: number) => {
    if (!manifest || manifest.items.length <= 1) return;
    const copy = manifest.items.filter((_, idx) => idx !== index);
    setManifest({...manifest, items: copy});
  };

  const handleResetSampleWorkspace = () => {
    if (!initialWorkspaceRef.current) return;
    setSettings(JSON.parse(JSON.stringify(initialWorkspaceRef.current.settings)));
    setManifest(JSON.parse(JSON.stringify(initialWorkspaceRef.current.manifest)));
    setThreadsScan(null);
    setExportInfo(null);
    setStatusBanner('Restored sample workspace manifest and settings.');
  };

  const backgroundCfg = settings?.background ?? {
    enabled: false,
    folder: 'background_gameplay',
    handle_seconds: 10.0,
    seed: null,
    supported_extensions: ['.mp4', '.mov', '.m4v', '.mkv', '.avi', '.webm'],
  };

  const updateBackgroundSettings = (
    patch: Partial<NonNullable<SettingsData['background']>>
  ) => {
    if (!settings) return;
    setSettings({
      ...settings,
      background: {...backgroundCfg, ...patch},
    });
  };

  const musicCfg = settings?.music ?? {
    enabled: false,
    library_folder: 'Music_Library',
    category: null,
    song: null,
    selection_mode: 'manual' as const,
    seed: null,
    gain_db: 0.0,
  };

  const updateMusicSettings = (patch: Partial<NonNullable<SettingsData['music']>>) => {
    if (!settings) return;
    setSettings({
      ...settings,
      music: {...musicCfg, ...patch},
    });
  };

  const activeCategoryScan = useMemo(() => {
    if (!musicScan || !musicCfg.category) return null;
    return musicScan.scanned.find((s) => s.name === musicCfg.category) ?? null;
  }, [musicScan, musicCfg.category]);

  const selectedTrackInfo = useMemo(() => {
    if (!activeCategoryScan || !musicCfg.song) return null;
    return (
      activeCategoryScan.tracks.find(
        (t) => t.relative_path === musicCfg.song || t.filename === musicCfg.song
      ) ?? null
    );
  }, [activeCategoryScan, musicCfg.song]);

  const imageAssets = useMemo(
    () => assets.filter((f) => /\.(png|jpg|jpeg|webp)$/i.test(f)),
    [assets]
  );
  const audioAssets = useMemo(
    () => assets.filter((f) => /\.(mp3|wav)$/i.test(f)),
    [assets]
  );
  const videoAssets = useMemo(
    () => assets.filter((f) => /\.mp4$/i.test(f)),
    [assets]
  );

  const handleBrowseDirectory = async (
    kind: DirectoryKind,
    title: string,
    currentValue?: string
  ) => {
    if (!desktopBridge?.isElectron) {
      setErrorMsg('Native Explorer dialogs are available in Desktop mode (npm run app:dev).');
      return;
    }
    setErrorMsg(null);
    const result = await desktopBridge.selectDirectory({
      kind,
      title,
      defaultPath: currentValue || undefined,
    });
    if (result.canceled) {
      return;
    }
    if (result.error || !result.path) {
      setErrorMsg(result.error || 'Failed to select folder.');
      return;
    }

    const chosen = result.path;
    if (kind === 'threads') {
      setThreadsFolder(chosen);
      setDesktopPrefs((prev) => ({...prev, recentThreadsFolder: chosen}));
      void scanThreadsFolder(chosen, settings);
    } else if (kind === 'background') {
      setBackgroundFolder(chosen);
      setDesktopPrefs((prev) => ({...prev, recentBackgroundFolder: chosen}));
      const nextSettings: SettingsData | null = settings
        ? {
            ...settings,
            background: {
              ...backgroundCfg,
              folder: chosen,
            },
          }
        : null;
      if (nextSettings) setSettings(nextSettings);
      void scanBackgroundFolder(chosen, liveContentFrames ?? summary?.duration, nextSettings);
    } else if (kind === 'music') {
      updateMusicSettings({library_folder: chosen, category: null, song: null});
      setDesktopPrefs((prev) => ({...prev, recentMusicLibraryFolder: chosen}));
      void scanMusicLibrary(
        chosen,
        null,
        liveContentFrames ?? summary?.duration,
        settings?.sequence.fps_numerator,
        settings?.sequence.fps_denominator
      );
    } else if (kind === 'output') {
      setOutputFolder(chosen);
      setOutputXmlPath(`${chosen.replace(/[\\/]+$/, '')}/Threads_Timeline_Generated.xml`);
      setDesktopPrefs((prev) => ({...prev, recentOutputFolder: chosen}));
    }
    setStatusBanner(`Selected folder: ${chosen}`);
  };

  const handleBrowsePopAudio = async () => {
    if (!desktopBridge?.isElectron || !manifest) {
      setErrorMsg('Native file picker is available in Desktop mode (npm run app:dev).');
      return;
    }
    setErrorMsg(null);
    const result = await desktopBridge.selectFile({
      kind: 'popAudio',
      title: 'Select Pop SFX Audio File',
      defaultPath: manifest.pop_audio,
    });
    if (result.canceled) return;
    if (result.error || !result.path) {
      setErrorMsg(result.error || 'Failed to select Pop SFX file.');
      return;
    }
    setManifest({...manifest, pop_audio: result.path});
    setDesktopPrefs((prev) => ({...prev, lastSelectedPopAudio: result.path || undefined}));
    setStatusBanner(`Selected Pop SFX: ${result.path}`);
  };

  const handleBrowseItemFile = async (
    itemIndex: number,
    kind: 'image' | 'voiceover' | 'memeVideo',
    title: string
  ) => {
    if (!desktopBridge?.isElectron || !manifest) {
      setErrorMsg('Native file picker is available in Desktop mode (npm run app:dev).');
      return;
    }
    setErrorMsg(null);
    const currentItem = manifest.items[itemIndex];
    const currentPath =
      kind === 'image'
        ? currentItem?.image
        : kind === 'voiceover'
        ? currentItem?.voiceover
        : currentItem?.meme || undefined;
    const result = await desktopBridge.selectFile({
      kind,
      title,
      defaultPath: currentPath,
    });
    if (result.canceled) return;
    if (result.error || !result.path) {
      setErrorMsg(result.error || 'Failed to select file.');
      return;
    }
    if (kind === 'image') {
      updateManifestItem(itemIndex, {image: result.path});
    } else if (kind === 'voiceover') {
      updateManifestItem(itemIndex, {voiceover: result.path});
    } else {
      updateManifestItem(itemIndex, {meme_enabled: true, meme: result.path});
      setDesktopPrefs((prev) => ({...prev, lastSelectedMemeVideo: result.path || undefined}));
    }
    setStatusBanner(`Selected file for ${currentItem?.id || 'item'}: ${result.path}`);
  };

  const handleChooseExportAndGenerate = async () => {
    if (!desktopBridge?.isElectron) {
      await handleGenerate();
      return;
    }
    setErrorMsg(null);
    const defaultTarget =
      outputXmlPath ||
      (outputFolder
        ? `${outputFolder.replace(/[\\/]+$/, '')}/Threads_Timeline_Generated.xml`
        : defaultExportDir
        ? `${defaultExportDir.replace(/[\\/]+$/, '')}/Threads_Timeline_Generated.xml`
        : undefined);
    // Pick destination path first (no xmlContent) so backend generates XML + derived_audio into that folder
    const result = await desktopBridge.saveXmlDialog({
      defaultPath: defaultTarget,
    });
    if (result.canceled) return;
    if (result.error || !result.filePath) {
      setErrorMsg(result.error || 'Failed to choose export XML path.');
      return;
    }
    setOutputXmlPath(result.filePath);
    const parent = result.filePath.replace(/[\\/][^\\/]+$/, '');
    if (parent && parent !== result.filePath) {
      setOutputFolder(parent);
    }
    await handleGenerate(result.filePath);
  };

  const handleOpenOutputFolder = async () => {
    if (!desktopBridge?.isElectron) {
      setErrorMsg('Open Output Folder is available in Desktop mode (npm run app:dev).');
      return;
    }
    const targetFolder =
      (exportInfo?.outputPath
        ? exportInfo.outputPath.replace(/[\\/][^\\/]+$/, '')
        : '') ||
      outputFolder.trim() ||
      (outputXmlPath ? outputXmlPath.replace(/[\\/][^\\/]+$/, '') : '') ||
      defaultExportDir;
    if (!targetFolder) {
      setErrorMsg('Please select an Output Folder or generate an XML export first.');
      return;
    }
    setErrorMsg(null);
    const res = await desktopBridge.openFolder(targetFolder);
    if (!res.ok) {
      setErrorMsg(res.error || `Cannot open folder: ${targetFolder}`);
      return;
    }
    setStatusBanner(`Opened folder: ${res.path || targetFolder}`);
  };

  const selectedAssetName = useMemo(() => {
    if (!selectedClip) return null;
    const found = assets.find((a) => a === selectedClip.name);
    return found ?? null;
  }, [selectedClip, assets]);

  const selectedPreviewSrc = useMemo(() => {
    if (!selectedClip) return null;
    if (selectedAssetName && !selectedClip.diskPath?.includes('derived_audio')) {
      return `/api/assets/${encodeURIComponent(selectedAssetName)}`;
    }
    if (selectedClip.diskPath) {
      return `/api/media-preview?path=${encodeURIComponent(selectedClip.diskPath)}`;
    }
    if (selectedAssetName) {
      return `/api/assets/${encodeURIComponent(selectedAssetName)}`;
    }
    return null;
  }, [selectedClip, selectedAssetName]);

  const selectedPreviewFileName = useMemo(() => {
    if (!selectedClip) return '';
    return selectedClip.diskPath || selectedAssetName || selectedClip.name;
  }, [selectedClip, selectedAssetName]);

  if (loading) {
    return (
      <div className="min-h-screen bg-zinc-950 text-zinc-200 flex items-center justify-center">
        <div className="flex items-center gap-3 text-sm text-zinc-400">
          <RefreshCw className="w-4 h-4 animate-spin" />
          Loading Threads Timeline Builder...
        </div>
      </div>
    );
  }

  const totalFrames = Math.max(1, summary?.duration || 1);
  const orderedVideoTracks = summary ? [...summary.videoTracks].reverse() : [];
  const orderedAudioTracks = summary ? summary.audioTracks : [];

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100 flex flex-col">
      {/* Header */}
      <header className="border-b border-zinc-800 bg-zinc-900/90 px-5 py-3 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-indigo-600/20 border border-indigo-500/40 flex items-center justify-center text-indigo-400">
            <Film className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-base font-semibold tracking-tight text-zinc-100">
              Threads Timeline Builder
            </h1>
            <p className="text-xs text-zinc-400">
              XMEML v5 (Final Cut Pro 7 XML) for Adobe Premiere Pro & DaVinci Resolve
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {summary && (
            <div className="hidden md:flex items-center gap-3 px-3 py-1.5 rounded-md bg-zinc-950 border border-zinc-800 text-xs text-zinc-300 font-mono mr-2">
              <span>{summary.width}×{summary.height}</span>
              <span className="text-zinc-600">•</span>
              <span>{summary.timebase}{summary.ntsc ? ' NTSC' : ''} fps</span>
              <span className="text-zinc-600">•</span>
              <span>{summary.duration}f ({framesToTime(summary.duration, fpsExact)})</span>
              <span className="text-zinc-600">•</span>
              <span>{summary.uniqueFilesCount} files</span>
            </div>
          )}

          <button
            onClick={() => void handleGenerate()}
            disabled={generating || !manifest || !settings}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-md bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-xs font-medium text-white transition cursor-pointer"
          >
            {generating ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
            Generate &amp; Export XML
          </button>

          <button
            onClick={handleRunTests}
            disabled={runningTests}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-zinc-800 hover:bg-zinc-700 disabled:opacity-50 border border-zinc-700 text-xs font-medium text-zinc-200 transition cursor-pointer"
          >
            {runningTests ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <FlaskConical className="w-3.5 h-3.5" />}
            Run Tests
          </button>

          {isElectronApp ? (
            <button
              type="button"
              onClick={() => void handleChooseExportAndGenerate()}
              disabled={generating || !manifest || !settings}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-zinc-800 hover:bg-zinc-700 disabled:opacity-50 border border-zinc-700 text-xs font-medium text-zinc-200 transition cursor-pointer"
            >
              <Save className="w-3.5 h-3.5" />
              Export XML As...
            </button>
          ) : (
            <a
              href="/api/download-xml"
              download={xmlName}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-xs font-medium text-zinc-200 transition"
            >
              <Download className="w-3.5 h-3.5" />
              Download XML
            </a>
          )}
        </div>
      </header>

      {/* Feedback banners */}
      {errorMsg && (
        <div className="mx-5 mt-4 px-4 py-2.5 rounded-md bg-rose-950/60 border border-rose-700/60 text-rose-200 text-xs flex items-start gap-2.5">
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
          <pre className="whitespace-pre-wrap font-mono">{errorMsg}</pre>
        </div>
      )}
      {statusBanner && !errorMsg && (
        <div className="mx-5 mt-4 px-4 py-2.5 rounded-md bg-emerald-950/50 border border-emerald-700/50 text-emerald-200 text-xs flex items-center gap-2.5">
          <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-400" />
          <span className="font-mono break-all">{statusBanner}</span>
        </div>
      )}
      {previewWarnings.length > 0 && (
        <div className="mx-5 mt-3 px-4 py-2 rounded-md bg-amber-950/40 border border-amber-700/50 text-amber-200 text-xs font-mono">
          {previewWarnings.join(' | ')}
        </div>
      )}

      {/* Main Content */}
      <main className="flex-1 p-5 space-y-5 max-w-[1600px] w-full mx-auto">
        {/* Timeline + Inspector Grid */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
          {/* NLE Multi-Track Timeline */}
          <section className="xl:col-span-8 bg-zinc-900/70 border border-zinc-800 rounded-lg overflow-hidden flex flex-col">
            <div className="px-4 py-2.5 border-b border-zinc-800 flex flex-wrap items-center justify-between gap-2 bg-zinc-900">
              <div className="flex items-center gap-2 text-xs font-medium text-zinc-200">
                <Layers className="w-4 h-4 text-indigo-400" />
                <span>Live Sequence Track Map: {summary?.name || 'Threads_Timeline'}</span>
                <span className="text-zinc-500 font-mono">
                  ({previewingPlan ? 'updating...' : `D=${liveContentFrames ?? summary?.duration ?? 0}f`})
                </span>
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-zinc-800 text-zinc-400">
                  V7 empty (manual watermark)
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-3 text-[11px] text-zinc-400">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-xs bg-sky-500 inline-block" /> V1 BG
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-xs bg-indigo-500 inline-block" /> V2 Threads
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-xs bg-amber-500 inline-block" /> V3 Meme
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-xs bg-emerald-500 inline-block" /> A1 VO
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-xs bg-rose-500 inline-block" /> A2 Pop
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-xs bg-cyan-500 inline-block" /> A3 Meme
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-xs bg-fuchsia-500 inline-block" /> A6 Music
                </span>
              </div>
            </div>

            <div className="p-3 space-y-3 overflow-x-auto">
              {/* Frame Ruler */}
              <div className="flex items-center">
                <div className="w-32 shrink-0 text-[11px] font-mono text-zinc-500 pr-2 text-right">
                  0f — {totalFrames}f
                </div>
                <div className="flex-1 h-5 border-b border-zinc-800 relative text-[10px] font-mono text-zinc-500">
                  {[0, 0.25, 0.5, 0.75, 1].map((pct) => {
                    const f = Math.round(totalFrames * pct);
                    return (
                      <div
                        key={pct}
                        style={{left: `${pct * 100}%`}}
                        className="absolute top-0 -translate-x-1/2 flex flex-col items-center"
                      >
                        <span>{f}f</span>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Video Tracks (V7 -> V1) */}
              <div className="space-y-1">
                {orderedVideoTracks.map((track) => {
                  const role = settings?.track_layout.video_tracks[String(track.index)] || 'empty';
                  const isEmpty = track.clips.length === 0;
                  return (
                    <div key={`v-${track.index}`} className="flex items-center gap-2">
                      <div className="w-32 shrink-0 flex items-center justify-between px-2 py-1 rounded bg-zinc-950 border border-zinc-800/80 text-[11px] font-mono">
                        <span className="text-zinc-300 font-semibold">V{track.index}</span>
                        <span className="text-zinc-500 truncate max-w-[78px]" title={role}>
                          {role}
                        </span>
                      </div>
                      <div
                        className={`flex-1 relative rounded border ${
                          isEmpty
                            ? 'h-6 bg-zinc-950/40 border-zinc-800/50'
                            : 'h-9 bg-zinc-950/80 border-zinc-800'
                        }`}
                      >
                        {track.clips.map((clip) => {
                          const leftPct = (clip.start / totalFrames) * 100;
                          const widthPct = Math.max(0.8, ((clip.end - clip.start) / totalFrames) * 100);
                          const isSelected = selectedClip?.id === clip.id;
                          const colorClass =
                            TRACK_COLORS[`video-${track.index}`] ||
                            'bg-zinc-700 border-zinc-500 text-zinc-100';
                          return (
                            <button
                              key={clip.id}
                              type="button"
                              onClick={() => setSelectedClip(clip)}
                              style={{left: `${leftPct}%`, width: `${widthPct}%`}}
                              title={`${clip.name} [${clip.start}..${clip.end})`}
                              className={`absolute top-0.5 bottom-0.5 rounded-sm border px-1.5 text-left overflow-hidden text-[10px] font-mono transition cursor-pointer ${colorClass} ${
                                isSelected ? 'ring-2 ring-white z-10' : 'opacity-90 hover:opacity-100'
                              }`}
                            >
                              <div className="truncate leading-tight font-medium">{clip.name}</div>
                              <div className="truncate text-[9px] opacity-80">
                                {clip.start}–{clip.end} ({clip.duration}f)
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="border-t border-zinc-800 my-1" />

              {/* Audio Tracks (A1 -> A6) */}
              <div className="space-y-1">
                {orderedAudioTracks.map((track) => {
                  const role = settings?.track_layout.audio_tracks[String(track.index)] || 'empty';
                  const isEmpty = track.clips.length === 0;
                  return (
                    <div key={`a-${track.index}`} className="flex items-center gap-2">
                      <div className="w-32 shrink-0 flex items-center justify-between px-2 py-1 rounded bg-zinc-950 border border-zinc-800/80 text-[11px] font-mono">
                        <span className="text-zinc-300 font-semibold">A{track.index}</span>
                        <span className="text-zinc-500 truncate max-w-[78px]" title={role}>
                          {role}
                        </span>
                      </div>
                      <div
                        className={`flex-1 relative rounded border ${
                          isEmpty
                            ? 'h-6 bg-zinc-950/40 border-zinc-800/50'
                            : 'h-9 bg-zinc-950/80 border-zinc-800'
                        }`}
                      >
                        {track.clips.map((clip) => {
                          const leftPct = (clip.start / totalFrames) * 100;
                          const widthPct = Math.max(0.8, ((clip.end - clip.start) / totalFrames) * 100);
                          const isSelected = selectedClip?.id === clip.id;
                          const colorClass =
                            TRACK_COLORS[`audio-${track.index}`] ||
                            'bg-zinc-700 border-zinc-500 text-zinc-100';
                          return (
                            <button
                              key={clip.id}
                              type="button"
                              onClick={() => setSelectedClip(clip)}
                              style={{left: `${leftPct}%`, width: `${widthPct}%`}}
                              title={`${clip.name} [${clip.start}..${clip.end})`}
                              className={`absolute top-0.5 bottom-0.5 rounded-sm border px-1.5 text-left overflow-hidden text-[10px] font-mono transition cursor-pointer ${colorClass} ${
                                isSelected ? 'ring-2 ring-white z-10' : 'opacity-90 hover:opacity-100'
                              }`}
                            >
                              <div className="truncate leading-tight font-medium">{clip.name}</div>
                              <div className="truncate text-[9px] opacity-80">
                                {clip.start}–{clip.end} ({clip.duration}f)
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </section>

          {/* Clip Inspector */}
          <aside className="xl:col-span-4 bg-zinc-900/70 border border-zinc-800 rounded-lg overflow-hidden flex flex-col">
            <div className="px-4 py-2.5 border-b border-zinc-800 bg-zinc-900 flex items-center justify-between">
              <span className="text-xs font-medium text-zinc-200">Clip & Media Inspector</span>
              {selectedClip && (
                <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-zinc-800 text-zinc-300">
                  {selectedClip.mediaKind === 'video' ? 'V' : 'A'}
                  {selectedClip.trackIndex} • {selectedClip.id}
                </span>
              )}
            </div>

            {selectedClip ? (
              <div className="p-4 space-y-3 text-xs flex-1">
                <div>
                  <div className="text-[11px] text-zinc-500">Clip Name</div>
                  <div className="font-mono text-zinc-100 break-all mt-0.5">{selectedClip.name}</div>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div className="bg-zinc-950 border border-zinc-800 rounded p-2">
                    <div className="text-[10px] text-zinc-500">Timeline [start, end)</div>
                    <div className="font-mono text-zinc-200 mt-0.5">
                      {selectedClip.start} .. {selectedClip.end}
                    </div>
                  </div>
                  <div className="bg-zinc-950 border border-zinc-800 rounded p-2">
                    <div className="text-[10px] text-zinc-500">Source [in, out)</div>
                    <div className="font-mono text-zinc-200 mt-0.5">
                      {selectedClip.inFrame} .. {selectedClip.outFrame}
                    </div>
                  </div>
                  <div className="bg-zinc-950 border border-zinc-800 rounded p-2">
                    <div className="text-[10px] text-zinc-500">Duration</div>
                    <div className="font-mono text-zinc-200 mt-0.5">
                      {selectedClip.duration}f ({framesToTime(selectedClip.duration, fpsExact)})
                    </div>
                  </div>
                </div>

                <div className="bg-zinc-950 border border-zinc-800 rounded p-2.5 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[10px] text-zinc-500">File ID & Pathurl</span>
                    <span className="font-mono text-[10px] text-indigo-400">
                      {selectedClip.fileId}
                      {selectedClip.isStill ? ' • stillframe' : ''}
                    </span>
                  </div>
                  <div className="font-mono text-[11px] text-zinc-300 break-all">
                    {selectedClip.pathurl}
                  </div>
                </div>

                {selectedClip.links.length > 0 && (
                  <div className="bg-zinc-950 border border-zinc-800 rounded p-2.5">
                    <div className="text-[10px] text-zinc-500 mb-1">Symmetric V3/A3 Links</div>
                    <div className="space-y-1">
                      {selectedClip.links.map((lk) => (
                        <div
                          key={`${lk.linkclipref}-${lk.mediatype}`}
                          className="font-mono text-[11px] text-cyan-300 flex justify-between"
                        >
                          <span>{lk.linkclipref}</span>
                          <span>
                            {lk.mediatype} T{lk.trackindex}:C{lk.clipindex}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {selectedPreviewSrc && (
                  <div className="pt-1">
                    <div className="text-[10px] text-zinc-500 mb-1.5">Source Media Preview</div>
                    {/\.(png|jpg|jpeg|webp|bmp|tif|tiff)$/i.test(selectedPreviewFileName) && (
                      <img
                        src={selectedPreviewSrc}
                        alt={selectedClip.name}
                        className="w-full max-h-48 object-contain rounded border border-zinc-800 bg-black"
                      />
                    )}
                    {/\.(mp4|mov|m4v|mkv|avi|webm)$/i.test(selectedPreviewFileName) && (
                      <video
                        key={selectedPreviewSrc}
                        controls
                        src={selectedPreviewSrc}
                        className="w-full max-h-48 rounded border border-zinc-800 bg-black"
                      />
                    )}
                    {/\.(mp3|wav|m4a|aac|flac|ogg)$/i.test(selectedPreviewFileName) && (
                      <audio
                        key={selectedPreviewSrc}
                        controls
                        src={selectedPreviewSrc}
                        className="w-full"
                      />
                    )}
                  </div>
                )}
              </div>
            ) : (
              <div className="p-6 text-xs text-zinc-500 flex-1 flex items-center justify-center">
                Click any clip on the timeline to inspect its XMEML fields.
              </div>
            )}
          </aside>
        </div>

        {/* Lower Workbench Tabs */}
        <section className="bg-zinc-900/70 border border-zinc-800 rounded-lg overflow-hidden">
          <div className="border-b border-zinc-800 px-3 bg-zinc-900 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1">
              {[
                {id: 'manifest', label: 'Manifest Items', icon: Film},
                {id: 'settings', label: 'Sequence Settings', icon: Settings2},
                {id: 'xml', label: 'XMEML v5 XML & Validator', icon: Code2},
                {id: 'diagnostics', label: 'Diagnostics & Tests', icon: ShieldCheck},
              ].map((tab) => {
                const Icon = tab.icon;
                const active = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id as ActiveTab)}
                    className={`inline-flex items-center gap-1.5 px-3 py-2.5 text-xs font-medium border-b-2 transition cursor-pointer ${
                      active
                        ? 'border-indigo-500 text-zinc-100'
                        : 'border-transparent text-zinc-400 hover:text-zinc-200'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    {tab.label}
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-3 py-1.5 text-xs">
              <label className="flex items-center gap-1.5 text-zinc-400">
                <span>Meme A3 Mode:</span>
                <select
                  value={memeAudioMode}
                  onChange={(e) =>
                    setMemeAudioMode(e.target.value as 'wav_fallback' | 'embedded')
                  }
                  className="bg-zinc-950 border border-zinc-700 rounded px-2 py-1 text-zinc-200 text-xs"
                >
                  <option value="wav_fallback">wav_fallback (Extract WAV)</option>
                  <option value="embedded">embedded (Same MP4 file)</option>
                </select>
              </label>

              <label className="flex items-center gap-1.5 text-zinc-400">
                <span>URL Host:</span>
                <select
                  value={urlHost}
                  onChange={(e) => setUrlHost(e.target.value as 'localhost' | '')}
                  className="bg-zinc-950 border border-zinc-700 rounded px-2 py-1 text-zinc-200 text-xs"
                >
                  <option value="localhost">file://localhost/...</option>
                  <option value="">file:///...</option>
                </select>
              </label>
            </div>
          </div>

          <div className="p-4">
            {activeTab === 'manifest' && manifest && (
              <div className="space-y-4">
                {/* Production Workflow Sources, Threads Scanner & Export Location */}
                <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3 space-y-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-medium text-zinc-200">
                      <Monitor className="w-3.5 h-3.5 text-indigo-400" />
                      <span>Production Workflow Sources &amp; Persistent Export</span>
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-zinc-400">
                        {isElectronApp
                          ? `Electron (${desktopInfo?.platform || 'desktop'})`
                          : 'Web Mode (native Explorer via npm run app:dev)'}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={handleResetSampleWorkspace}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-[11px] text-zinc-300 cursor-pointer"
                      >
                        <RotateCcw className="w-3 h-3" />
                        Reset Sample
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleChooseExportAndGenerate()}
                        disabled={generating || !manifest || !settings}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-indigo-600/80 hover:bg-indigo-600 disabled:opacity-40 border border-indigo-500 text-[11px] text-white cursor-pointer"
                      >
                        <Save className="w-3 h-3" />
                        {isElectronApp ? 'Choose Output & Export XML' : 'Generate & Export XML'}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleOpenOutputFolder()}
                        disabled={!isElectronApp}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 disabled:opacity-40 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                      >
                        <ExternalLink className="w-3 h-3" />
                        Open Output Folder
                      </button>
                    </div>
                  </div>

                  {/* Row 1: Threads Folder Scanner & Output Folder */}
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                    <div className="bg-zinc-900/70 border border-zinc-800 rounded p-2.5 space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-medium text-zinc-200 flex items-center gap-1.5">
                          <FolderSearch className="w-3.5 h-3.5 text-indigo-400" />
                          Threads Content Folder (Auto-pair Images &amp; Voiceovers)
                        </span>
                        <div className="flex items-center gap-1.5">
                          {isElectronApp && (
                            <button
                              type="button"
                              onClick={() =>
                                void handleBrowseDirectory(
                                  'threads',
                                  'Select Threads Content Folder',
                                  threadsFolder
                                )
                              }
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-[10px] text-zinc-200 cursor-pointer"
                            >
                              <FolderOpen className="w-3 h-3" />
                              Browse
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => void scanThreadsFolder(threadsFolder, settings)}
                            disabled={scanningThreads || !threadsFolder.trim()}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-indigo-700 hover:bg-indigo-600 disabled:opacity-40 text-[10px] text-white cursor-pointer"
                          >
                            <RefreshCw className={`w-3 h-3 ${scanningThreads ? 'animate-spin' : ''}`} />
                            Scan Threads
                          </button>
                        </div>
                      </div>
                      <input
                        type="text"
                        placeholder="Path to Threads folder containing images + voiceovers..."
                        value={threadsFolder}
                        onChange={(e) => setThreadsFolder(e.target.value)}
                        className="w-full bg-zinc-950 border border-zinc-700 rounded px-2 py-1 font-mono text-[11px] text-zinc-200"
                      />
                      {threadsScan?.exists && (
                        <div className="text-[10px] font-mono space-y-1">
                          <div className="text-emerald-400">
                            Paired {threadsScan.valid_item_count}/{threadsScan.matched_count} item(s) •{' '}
                            Unmatched img: {threadsScan.unmatched_images?.length || 0} •{' '}
                            Unmatched VO: {threadsScan.unmatched_voiceovers?.length || 0} •{' '}
                            Corrupt/Invalid: {threadsScan.invalid_files?.length || 0}
                          </div>
                          {(threadsScan.unmatched_images?.length || 0) > 0 && (
                            <div className="text-amber-300">
                              Unmatched images:{' '}
                              {threadsScan.unmatched_images!.map((u) => u.name).join(', ')}
                            </div>
                          )}
                          {(threadsScan.unmatched_voiceovers?.length || 0) > 0 && (
                            <div className="text-amber-300">
                              Unmatched VOs:{' '}
                              {threadsScan.unmatched_voiceovers!.map((u) => u.name).join(', ')}
                            </div>
                          )}
                          {(threadsScan.invalid_files?.length || 0) > 0 && (
                            <div className="text-rose-400">
                              Invalid files:{' '}
                              {threadsScan
                                .invalid_files!.map((f) => `${f.name} (${f.reason})`)
                                .join('; ')}
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="bg-zinc-900/70 border border-zinc-800 rounded p-2.5 space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-medium text-zinc-200 flex items-center gap-1.5">
                          <Save className="w-3.5 h-3.5 text-emerald-400" />
                          Persistent Output XML &amp; Derived Audio Destination
                        </span>
                        {isElectronApp && (
                          <button
                            type="button"
                            onClick={() =>
                              void handleBrowseDirectory(
                                'output',
                                'Select Output XML Folder',
                                outputFolder || defaultExportDir
                              )
                            }
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-[10px] text-zinc-200 cursor-pointer"
                          >
                            <FolderOpen className="w-3 h-3" />
                            Browse Folder
                          </button>
                        )}
                      </div>
                      <input
                        type="text"
                        placeholder={
                          defaultExportDir
                            ? `${defaultExportDir}/Threads_Timeline_Generated.xml`
                            : 'exports/Threads_Timeline_Generated.xml'
                        }
                        value={outputXmlPath}
                        onChange={(e) => setOutputXmlPath(e.target.value)}
                        className="w-full bg-zinc-950 border border-zinc-700 rounded px-2 py-1 font-mono text-[11px] text-zinc-200"
                      />
                      {exportInfo ? (
                        <div className="text-[10px] font-mono space-y-0.5 text-emerald-300">
                          <div className="truncate" title={exportInfo.outputPath}>
                            Saved XML: {exportInfo.outputPath}
                          </div>
                          <div>
                            Media verified:{' '}
                            {exportInfo.mediaCheck?.existing_files ?? 0}/
                            {exportInfo.mediaCheck?.total_files ?? 0} online • Derived WAVs:{' '}
                            {exportInfo.derivedWavs.length}{' '}
                            {exportInfo.derivedAudioDir ? `(${exportInfo.derivedAudioDir})` : ''}
                          </div>
                        </div>
                      ) : (
                        <div className="text-[10px] font-mono text-zinc-500">
                          Default persistent folder: {defaultExportDir || 'exports/'} (derived WAVs kept next to XML)
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                {/* Shared Pop SFX (Single File) */}
                <div className="flex flex-wrap items-center justify-between gap-3 bg-zinc-950 border border-zinc-800 rounded-md p-3">
                  <div className="flex flex-wrap items-center gap-2 text-xs flex-1 min-w-[280px]">
                    <FileAudio className="w-3.5 h-3.5 text-rose-400 shrink-0" />
                    <span className="text-zinc-400 shrink-0">Pop SFX File (A2):</span>
                    <input
                      type="text"
                      value={manifest.pop_audio}
                      onChange={(e) => setManifest({...manifest, pop_audio: e.target.value})}
                      className="flex-1 min-w-[220px] bg-zinc-900 border border-zinc-700 rounded px-2 py-1 font-mono text-[11px] text-rose-200"
                    />
                    {isElectronApp && (
                      <button
                        type="button"
                        onClick={() => void handleBrowsePopAudio()}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                      >
                        <FolderOpen className="w-3 h-3" />
                        Browse Pop Audio
                      </button>
                    )}
                  </div>
                  <div className="text-[11px] text-zinc-500 font-mono">
                    VO + Meme (0.50s tail trim when Meme) • Pop at next image start • V2 Scale 120%
                  </div>
                </div>

                {/* Auto Background V1 Controls (Preserves 10s Hidden Handles) */}
                <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3 space-y-2.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <label className="inline-flex items-center gap-2 font-medium text-zinc-200 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={Boolean(backgroundCfg.enabled)}
                        onChange={(e) => {
                          const enabled = e.target.checked;
                          updateBackgroundSettings({enabled});
                          if (enabled && backgroundCfg.folder.trim()) {
                            void scanBackgroundFolder(
                              backgroundCfg.folder,
                              liveContentFrames ?? summary?.duration,
                              {...settings!, background: {...backgroundCfg, enabled}}
                            );
                          }
                        }}
                      />
                      <Video className="w-3.5 h-3.5 text-sky-400" />
                      <span>Enable Auto Background (V1)</span>
                      <span className="text-[11px] font-mono text-zinc-500">
                        {backgroundCfg.enabled ? 'ENABLED' : 'OFF'}
                      </span>
                    </label>

                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-zinc-400 text-[11px]">Gameplay Folder:</span>
                      <input
                        type="text"
                        value={backgroundCfg.folder}
                        onChange={(e) => {
                          setBackgroundFolder(e.target.value);
                          updateBackgroundSettings({folder: e.target.value});
                        }}
                        className="bg-zinc-900 border border-zinc-700 rounded px-2 py-1 font-mono text-[11px] text-zinc-200 w-56"
                      />
                      {isElectronApp && (
                        <button
                          type="button"
                          onClick={() =>
                            void handleBrowseDirectory(
                              'background',
                              'Select Gameplay Background Folder',
                              backgroundCfg.folder || backgroundFolder
                            )
                          }
                          className="inline-flex items-center gap-1 px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                        >
                          <FolderOpen className="w-3 h-3" />
                          Browse
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          void scanBackgroundFolder(
                            backgroundCfg.folder,
                            liveContentFrames ?? summary?.duration,
                            settings
                          )
                        }
                        disabled={scanningBackground || !backgroundCfg.folder.trim()}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 disabled:opacity-40 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                      >
                        <RefreshCw
                          className={`w-3 h-3 ${scanningBackground ? 'animate-spin' : ''}`}
                        />
                        Scan
                      </button>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-zinc-800/80 text-[11px] font-mono">
                    <div className="flex flex-wrap items-center gap-3 text-zinc-400">
                      <span className="px-2 py-0.5 rounded bg-sky-950/60 border border-sky-800 text-sky-300">
                        Locked Hidden Handles: {backgroundCfg.handle_seconds.toFixed(1)}s before &amp; after
                        {backgroundScan?.handle_frames ? ` (H=${backgroundScan.handle_frames}f)` : ''}
                      </span>
                      {backgroundScan?.exists && (
                        <span
                          className={
                            (backgroundScan.eligible_count ?? 0) > 0
                              ? 'text-emerald-400'
                              : 'text-rose-400'
                          }
                        >
                          Pool: {backgroundScan.eligible_count ?? 0} eligible /{' '}
                          {backgroundScan.valid_count ?? 0} valid /{' '}
                          {backgroundScan.total_files ?? 0} files
                          {backgroundScan.required_window_frames
                            ? ` (need >= ${backgroundScan.required_window_frames}f = D ${backgroundScan.required_content_frames}f + 2*H)`
                            : ''}
                        </span>
                      )}
                      {backgroundScan && !backgroundScan.exists && backgroundScan.error && (
                        <span className="text-amber-300">{backgroundScan.error}</span>
                      )}
                    </div>

                    <label className="inline-flex items-center gap-1.5 text-zinc-400">
                      <span>Seed:</span>
                      <input
                        type="number"
                        placeholder="auto"
                        value={backgroundCfg.seed ?? ''}
                        onChange={(e) =>
                          updateBackgroundSettings({
                            seed: e.target.value === '' ? null : Number(e.target.value),
                          })
                        }
                        className="w-24 bg-zinc-900 border border-zinc-700 rounded px-2 py-0.5 font-mono text-[11px] text-zinc-200"
                      />
                    </label>
                  </div>
                </div>

                {/* Music Library (A6) Controls */}
                <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3 space-y-2.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <label className="inline-flex items-center gap-2 font-medium text-zinc-200 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={Boolean(musicCfg.enabled)}
                        onChange={(e) => {
                          const enabled = e.target.checked;
                          updateMusicSettings({enabled});
                          if (enabled) {
                            void scanMusicLibrary(
                              musicCfg.library_folder,
                              musicCfg.category,
                              liveContentFrames ?? summary?.duration,
                              settings?.sequence.fps_numerator,
                              settings?.sequence.fps_denominator
                            );
                          }
                        }}
                      />
                      <Music className="w-3.5 h-3.5 text-fuchsia-400" />
                      <span>Background Music Track (A6)</span>
                      <span className="text-[11px] font-mono text-zinc-500">
                        {musicCfg.enabled ? 'ENABLED' : 'OFF (default)'}
                      </span>
                      {liveContentFrames && (
                        <span className="text-[10px] font-mono text-zinc-400">
                          • Min length D={liveContentFrames}f (
                          {framesToTime(liveContentFrames, fpsExact)})
                        </span>
                      )}
                    </label>

                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-zinc-400 text-[11px]">Library Root Folder:</span>
                      <input
                        type="text"
                        value={musicCfg.library_folder}
                        onChange={(e) => updateMusicSettings({library_folder: e.target.value})}
                        className="bg-zinc-900 border border-zinc-700 rounded px-2 py-1 font-mono text-[11px] text-zinc-200 w-52"
                      />
                      {isElectronApp && (
                        <button
                          type="button"
                          onClick={() =>
                            void handleBrowseDirectory(
                              'music',
                              'Select Music Library Root Folder',
                              musicCfg.library_folder
                            )
                          }
                          className="inline-flex items-center gap-1 px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                        >
                          <FolderOpen className="w-3 h-3" />
                          Browse Folder
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          void scanMusicLibrary(
                            musicCfg.library_folder,
                            musicCfg.category,
                            liveContentFrames ?? summary?.duration,
                            settings?.sequence.fps_numerator,
                            settings?.sequence.fps_denominator
                          )
                        }
                        disabled={scanningMusic}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                      >
                        <RefreshCw className={`w-3 h-3 ${scanningMusic ? 'animate-spin' : ''}`} />
                        Scan
                      </button>
                    </div>
                  </div>

                  {musicCfg.enabled && (
                    <div className="grid grid-cols-1 md:grid-cols-4 gap-3 pt-1 border-t border-zinc-800/80">
                      <label className="block">
                        <span className="text-[11px] text-zinc-400">Category</span>
                        <select
                          value={musicCfg.category || ''}
                          onChange={(e) => {
                            const nextCat = e.target.value || null;
                            updateMusicSettings({category: nextCat, song: null});
                            void scanMusicLibrary(
                              musicCfg.library_folder,
                              nextCat,
                              liveContentFrames ?? summary?.duration,
                              settings?.sequence.fps_numerator,
                              settings?.sequence.fps_denominator
                            );
                          }}
                          className="mt-1 w-full bg-zinc-900 border border-zinc-700 rounded px-2 py-1.5 font-mono text-[11px] text-zinc-200"
                        >
                          <option value="">
                            {musicScan?.exists
                              ? '-- Select Category --'
                              : '(Library folder not found)'}
                          </option>
                          {(musicScan?.categories || []).map((cat) => (
                            <option key={cat} value={cat}>
                              {cat}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="block">
                        <span className="text-[11px] text-zinc-400">Selection Mode</span>
                        <select
                          value={musicCfg.selection_mode}
                          onChange={(e) =>
                            updateMusicSettings({
                              selection_mode: e.target.value as 'manual' | 'random',
                            })
                          }
                          className="mt-1 w-full bg-zinc-900 border border-zinc-700 rounded px-2 py-1.5 font-mono text-[11px] text-zinc-200"
                        >
                          <option value="manual">Manual Song</option>
                          <option value="random">Random in Category (&gt;= D)</option>
                        </select>
                      </label>

                      {musicCfg.selection_mode === 'manual' ? (
                        <label className="block">
                          <span className="text-[11px] text-zinc-400">Song</span>
                          <select
                            value={musicCfg.song || ''}
                            onChange={(e) => updateMusicSettings({song: e.target.value || null})}
                            disabled={!activeCategoryScan}
                            className="mt-1 w-full bg-zinc-900 border border-zinc-700 rounded px-2 py-1.5 font-mono text-[11px] text-zinc-200 disabled:opacity-50"
                          >
                            <option value="">-- Select Song --</option>
                            {(activeCategoryScan?.tracks || []).map((t) => {
                              const durTxt =
                                t.duration_seconds != null ? `${t.duration_seconds.toFixed(2)}s` : '?';
                              const statusTxt = !t.valid
                                ? `INVALID: ${t.rejection_reason}`
                                : t.eligible_for_duration === false
                                ? `TOO SHORT (${durTxt})`
                                : `OK (${durTxt})`;
                              return (
                                <option key={t.relative_path} value={t.relative_path}>
                                  {t.relative_path} — {statusTxt}
                                </option>
                              );
                            })}
                          </select>
                          {selectedTrackInfo && (
                            <div
                              className={`mt-1 text-[10px] font-mono ${
                                selectedTrackInfo.valid && selectedTrackInfo.eligible_for_duration !== false
                                  ? 'text-emerald-400'
                                  : 'text-rose-400'
                              }`}
                            >
                              {selectedTrackInfo.valid
                                ? `${selectedTrackInfo.audio_codec || 'audio'} • ${selectedTrackInfo.duration_seconds?.toFixed(2)}s (${selectedTrackInfo.source_total_frames ?? '?'}f)${selectedTrackInfo.eligible_for_duration === false ? ' • SHORTER THAN D' : ' • Eligible'}`
                                : `Invalid: ${selectedTrackInfo.rejection_reason}`}
                            </div>
                          )}
                        </label>
                      ) : (
                        <label className="block">
                          <span className="text-[11px] text-zinc-400">Random Seed (optional)</span>
                          <input
                            type="number"
                            placeholder="auto"
                            value={musicCfg.seed ?? ''}
                            onChange={(e) =>
                              updateMusicSettings({
                                seed: e.target.value === '' ? null : Number(e.target.value),
                              })
                            }
                            className="mt-1 w-full bg-zinc-900 border border-zinc-700 rounded px-2 py-1.5 font-mono text-[11px] text-zinc-200"
                          />
                          {activeCategoryScan && (
                            <div className="mt-1 text-[10px] font-mono text-zinc-400">
                              Pool: {activeCategoryScan.eligible_count} eligible /{' '}
                              {activeCategoryScan.valid_count} valid / {activeCategoryScan.total_files}{' '}
                              files
                            </div>
                          )}
                        </label>
                      )}

                      <label className="block">
                        <span className="text-[11px] text-zinc-400">Gain (dB)</span>
                        <input
                          type="number"
                          step="0.5"
                          min="-96"
                          max="20"
                          value={musicCfg.gain_db}
                          onChange={(e) =>
                            updateMusicSettings({gain_db: Number(e.target.value) || 0})
                          }
                          className="mt-1 w-full bg-zinc-900 border border-zinc-700 rounded px-2 py-1.5 font-mono text-[11px] text-zinc-200"
                        />
                      </label>
                    </div>
                  )}
                </div>

                {/* Manifest Items Header + Add Button */}
                <div className="flex items-center justify-between text-xs">
                  <div className="text-zinc-400">
                    Active Content Items ({manifest.items.length}) • Total Duration D ={' '}
                    <span className="font-mono text-zinc-200">
                      {liveContentFrames ?? summary?.duration ?? 0}f (
                      {framesToTime(liveContentFrames ?? summary?.duration ?? 0, fpsExact)})
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={handleAddManifestItem}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                  >
                    <Plus className="w-3 h-3" />
                    Add Item
                  </button>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-zinc-800 text-zinc-400">
                        <th className="py-2 px-2.5 font-medium">Item</th>
                        <th className="py-2 px-2.5 font-medium">Thread Image (V2)</th>
                        <th className="py-2 px-2.5 font-medium">Voiceover (A1)</th>
                        <th className="py-2 px-2.5 font-medium">Meme Video (V3)</th>
                        <th className="py-2 px-2.5 font-medium">Duration (s)</th>
                        <th className="py-2 px-2.5 font-medium">Meme Audio (A3)</th>
                        <th className="py-2 px-2.5 font-medium text-right">Order</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-800/70">
                      {manifest.items.map((item, idx) => {
                        const itemSum = liveItemSummaries[idx];
                        return (
                          <tr key={`${item.id}-${idx}`} className="hover:bg-zinc-900/50">
                            <td className="py-2.5 px-2.5 align-top">
                              <div className="font-mono font-semibold text-zinc-200">{item.id}</div>
                              <div className="text-[11px] text-zinc-500 max-w-[220px] mt-0.5 truncate" title={item.description}>
                                {item.description}
                              </div>
                              {itemSum && (
                                <div className="text-[10px] font-mono text-indigo-300/90 mt-1">
                                  VO:{itemSum.vo_frames}f
                                  {itemSum.vo_trimmed_frames > 0
                                    ? ` (-${itemSum.vo_trimmed_frames}f)`
                                    : ''}{' '}
                                  • Meme:{itemSum.meme_frames}f • V2:{itemSum.image_frames}f
                                </div>
                              )}
                            </td>
                            <td className="py-2.5 px-2.5 align-top">
                              <div className="flex items-center gap-1.5">
                                <select
                                  value={item.image}
                                  title={item.image}
                                  onChange={(e) => updateManifestItem(idx, {image: e.target.value})}
                                  className="bg-zinc-950 border border-zinc-800 rounded px-2 py-1 font-mono text-[11px] text-zinc-200 max-w-[190px]"
                                >
                                  {item.image &&
                                    !imageAssets.some((f) => `test_assets/${f}` === item.image) && (
                                      <option value={item.image}>
                                        {item.image.split(/[\\/]/).pop() || item.image}
                                      </option>
                                    )}
                                  {imageAssets.map((f) => (
                                    <option key={f} value={`test_assets/${f}`}>
                                      {f}
                                    </option>
                                  ))}
                                </select>
                                {isElectronApp && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      void handleBrowseItemFile(
                                        idx,
                                        'image',
                                        `Select Image for ${item.id}`
                                      )
                                    }
                                    title="Browse Image File"
                                    className="px-1.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-zinc-200 cursor-pointer"
                                  >
                                    <FolderOpen className="w-3 h-3" />
                                  </button>
                                )}
                              </div>
                            </td>
                            <td className="py-2.5 px-2.5 align-top">
                              <div className="flex items-center gap-1.5">
                                <select
                                  value={item.voiceover}
                                  title={item.voiceover}
                                  onChange={(e) =>
                                    updateManifestItem(idx, {voiceover: e.target.value})
                                  }
                                  className="bg-zinc-950 border border-zinc-800 rounded px-2 py-1 font-mono text-[11px] text-zinc-200 max-w-[180px]"
                                >
                                  {item.voiceover &&
                                    !audioAssets.some(
                                      (f) => `test_assets/${f}` === item.voiceover
                                    ) && (
                                      <option value={item.voiceover}>
                                        {item.voiceover.split(/[\\/]/).pop() || item.voiceover}
                                      </option>
                                    )}
                                  {audioAssets.map((f) => (
                                    <option key={f} value={`test_assets/${f}`}>
                                      {f}
                                    </option>
                                  ))}
                                </select>
                                {isElectronApp && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      void handleBrowseItemFile(
                                        idx,
                                        'voiceover',
                                        `Select Voiceover for ${item.id}`
                                      )
                                    }
                                    title="Browse Voiceover Audio File"
                                    className="px-1.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-zinc-200 cursor-pointer"
                                  >
                                    <FolderOpen className="w-3 h-3" />
                                  </button>
                                )}
                              </div>
                            </td>
                            <td className="py-2.5 px-2.5 align-top">
                              <div className="flex items-center gap-1.5">
                                <input
                                  type="checkbox"
                                  checked={item.meme_enabled}
                                  onChange={(e) =>
                                    updateManifestItem(idx, {
                                      meme_enabled: e.target.checked,
                                      meme:
                                        e.target.checked && !item.meme && videoAssets[0]
                                          ? `test_assets/${videoAssets[0]}`
                                          : item.meme,
                                    })
                                  }
                                />
                                <select
                                  disabled={!item.meme_enabled}
                                  value={item.meme || ''}
                                  title={item.meme || ''}
                                  onChange={(e) =>
                                    updateManifestItem(idx, {meme: e.target.value || null})
                                  }
                                  className="bg-zinc-950 border border-zinc-800 rounded px-2 py-1 font-mono text-[11px] text-zinc-200 disabled:opacity-40 max-w-[170px]"
                                >
                                  <option value="">None</option>
                                  {item.meme &&
                                    !videoAssets.some((f) => `test_assets/${f}` === item.meme) && (
                                      <option value={item.meme}>
                                        {item.meme.split(/[\\/]/).pop() || item.meme}
                                      </option>
                                    )}
                                  {videoAssets.map((f) => (
                                    <option key={f} value={`test_assets/${f}`}>
                                      {f}
                                    </option>
                                  ))}
                                </select>
                                {isElectronApp && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      void handleBrowseItemFile(
                                        idx,
                                        'memeVideo',
                                        `Select Meme Video for ${item.id}`
                                      )
                                    }
                                    title="Browse Meme Video outside workspace"
                                    className="px-1.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-zinc-200 cursor-pointer"
                                  >
                                    <FolderOpen className="w-3 h-3" />
                                  </button>
                                )}
                              </div>
                            </td>
                            <td className="py-2.5 px-2.5 align-top">
                              <input
                                type="number"
                                step="0.1"
                                min="0"
                                disabled={!item.meme_enabled}
                                value={item.meme_duration_seconds}
                                onChange={(e) =>
                                  updateManifestItem(idx, {
                                    meme_duration_seconds: Number(e.target.value),
                                  })
                                }
                                className="w-20 bg-zinc-950 border border-zinc-800 rounded px-2 py-1 font-mono text-[11px] text-zinc-200 disabled:opacity-40"
                              />
                            </td>
                            <td className="py-2.5 px-2.5 align-top">
                              <button
                                type="button"
                                disabled={!item.meme_enabled}
                                onClick={() =>
                                  updateManifestItem(idx, {
                                    meme_audio_enabled: !item.meme_audio_enabled,
                                  })
                                }
                                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border text-[11px] font-mono disabled:opacity-40 cursor-pointer ${
                                  item.meme_audio_enabled
                                    ? 'bg-cyan-950/60 border-cyan-700 text-cyan-200'
                                    : 'bg-zinc-950 border-zinc-800 text-zinc-400'
                                }`}
                              >
                                {item.meme_audio_enabled ? (
                                  <>
                                    <Volume2 className="w-3 h-3" /> Enabled
                                  </>
                                ) : (
                                  <>
                                    <VolumeX className="w-3 h-3" /> Muted
                                  </>
                                )}
                              </button>
                            </td>
                            <td className="py-2.5 px-2.5 align-top text-right whitespace-nowrap">
                              <div className="inline-flex items-center gap-1">
                                <button
                                  type="button"
                                  onClick={() => handleMoveManifestItem(idx, -1)}
                                  disabled={idx === 0}
                                  title="Move Up"
                                  className="p-1 rounded bg-zinc-900 hover:bg-zinc-800 disabled:opacity-30 border border-zinc-800 text-zinc-300 cursor-pointer"
                                >
                                  <ArrowUp className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleMoveManifestItem(idx, 1)}
                                  disabled={idx === manifest.items.length - 1}
                                  title="Move Down"
                                  className="p-1 rounded bg-zinc-900 hover:bg-zinc-800 disabled:opacity-30 border border-zinc-800 text-zinc-300 cursor-pointer"
                                >
                                  <ArrowDown className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleRemoveManifestItem(idx)}
                                  disabled={manifest.items.length <= 1}
                                  title="Remove Item"
                                  className="p-1 rounded bg-zinc-900 hover:bg-rose-950 disabled:opacity-30 border border-zinc-800 text-rose-400 cursor-pointer"
                                >
                                  <Trash2 className="w-3 h-3" />
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {activeTab === 'settings' && settings && (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
                <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3.5 space-y-2.5">
                  <div className="font-semibold text-zinc-200">Sequence Format</div>
                  <label className="block">
                    <span className="text-zinc-400">Sequence Name</span>
                    <input
                      type="text"
                      value={settings.sequence.name}
                      onChange={(e) =>
                        setSettings({
                          ...settings,
                          sequence: {...settings.sequence, name: e.target.value},
                        })
                      }
                      className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                    />
                  </label>
                  <div className="grid grid-cols-2 gap-2">
                    <label className="block">
                      <span className="text-zinc-400">Width</span>
                      <input
                        type="number"
                        value={settings.sequence.width}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            sequence: {...settings.sequence, width: Number(e.target.value)},
                          })
                        }
                        className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                      />
                    </label>
                    <label className="block">
                      <span className="text-zinc-400">Height</span>
                      <input
                        type="number"
                        value={settings.sequence.height}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            sequence: {...settings.sequence, height: Number(e.target.value)},
                          })
                        }
                        className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                      />
                    </label>
                  </div>
                </div>

                <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3.5 space-y-2.5">
                  <div className="font-semibold text-zinc-200">Frame Rate & Audio</div>
                  <div className="grid grid-cols-2 gap-2">
                    <label className="block">
                      <span className="text-zinc-400">FPS Numerator</span>
                      <input
                        type="number"
                        value={settings.sequence.fps_numerator}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            sequence: {
                              ...settings.sequence,
                              fps_numerator: Number(e.target.value),
                            },
                          })
                        }
                        className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                      />
                    </label>
                    <label className="block">
                      <span className="text-zinc-400">FPS Denominator</span>
                      <input
                        type="number"
                        value={settings.sequence.fps_denominator}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            sequence: {
                              ...settings.sequence,
                              fps_denominator: Number(e.target.value),
                            },
                          })
                        }
                        className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                      />
                    </label>
                  </div>
                  <label className="block">
                    <span className="text-zinc-400">Audio Sample Rate (Hz)</span>
                    <input
                      type="number"
                      value={settings.sequence.audio_sample_rate}
                      onChange={(e) =>
                        setSettings({
                          ...settings,
                          sequence: {
                            ...settings.sequence,
                            audio_sample_rate: Number(e.target.value),
                          },
                        })
                      }
                      className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                    />
                  </label>
                </div>

                <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3.5 space-y-2.5">
                  <div className="font-semibold text-zinc-200">Timeline Policy</div>
                  <label className="block">
                    <span className="text-zinc-400">Default Gap Seconds</span>
                    <input
                      type="number"
                      step="0.1"
                      value={settings.timeline.default_gap_seconds}
                      onChange={(e) =>
                        setSettings({
                          ...settings,
                          timeline: {
                            ...settings.timeline,
                            default_gap_seconds: Number(e.target.value),
                          },
                        })
                      }
                      className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                    />
                  </label>
                  <label className="block">
                    <span className="text-zinc-400">Default Still Duration (frames)</span>
                    <input
                      type="number"
                      value={settings.timeline.default_still_duration_frames}
                      onChange={(e) =>
                        setSettings({
                          ...settings,
                          timeline: {
                            ...settings.timeline,
                            default_still_duration_frames: Number(e.target.value),
                          },
                        })
                      }
                      className="mt-1 w-full bg-zinc-900 border border-zinc-800 rounded px-2.5 py-1.5 font-mono text-zinc-100"
                    />
                  </label>
                </div>
              </div>
            )}

            {activeTab === 'xml' && (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-zinc-400">
                    Edit or paste XMEML v5 XML and validate against local <code className="text-zinc-200">xmeml_v5.dtd</code>
                  </span>
                  <button
                    type="button"
                    onClick={handleValidateXml}
                    disabled={validating || !xml.trim()}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-xs font-medium text-white cursor-pointer"
                  >
                    <ShieldCheck className="w-3.5 h-3.5" />
                    {validating ? 'Validating...' : 'Validate DTD & Structure'}
                  </button>
                </div>
                <textarea
                  value={xml}
                  onChange={(e) => setXml(e.target.value)}
                  spellCheck={false}
                  className="w-full h-80 bg-zinc-950 border border-zinc-800 rounded-md p-3 font-mono text-xs text-zinc-200 focus:outline-none focus:border-indigo-500"
                />
              </div>
            )}

            {activeTab === 'diagnostics' && (
              <div className="space-y-4">
                {reports.validation && (
                  <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3">
                    <div className="text-xs font-semibold text-emerald-400 mb-1.5">
                      XMEML v5 DTD & Structural Validation
                    </div>
                    <pre className="text-xs font-mono text-zinc-300 whitespace-pre-wrap">
                      {reports.validation}
                    </pre>
                  </div>
                )}

                {reports.backgroundReport && (
                  <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3">
                    <div className="text-xs font-semibold text-sky-400 mb-1.5">
                      Auto Background V1 Selection Report (10s Hidden Handles)
                    </div>
                    <pre className="text-xs font-mono text-zinc-300 whitespace-pre-wrap">
                      {reports.backgroundReport}
                    </pre>
                  </div>
                )}

                {reports.musicReport && (
                  <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3">
                    <div className="text-xs font-semibold text-fuchsia-400 mb-1.5">
                      Music A6 Selection Report
                    </div>
                    <pre className="text-xs font-mono text-zinc-300 whitespace-pre-wrap">
                      {reports.musicReport}
                    </pre>
                  </div>
                )}

                {reports.memeAudioReport && (
                  <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3">
                    <div className="text-xs font-semibold text-cyan-400 mb-1.5">
                      Meme Audio A3 Diagnostic Report
                    </div>
                    <pre className="text-xs font-mono text-zinc-300 whitespace-pre-wrap">
                      {reports.memeAudioReport}
                    </pre>
                  </div>
                )}

                {reports.mediaReport && (
                  <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3">
                    <div className="text-xs font-semibold text-indigo-400 mb-1.5">
                      Media Pathurl & Disk Existence Report
                    </div>
                    <pre className="text-xs font-mono text-zinc-300 whitespace-pre-wrap">
                      {reports.mediaReport}
                    </pre>
                  </div>
                )}

                {testOutput && (
                  <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3">
                    <div className="text-xs font-semibold text-amber-400 mb-1.5">
                      Python Unit & Integration Tests (test_timeline.py)
                    </div>
                    <pre className="text-xs font-mono text-zinc-300 whitespace-pre-wrap">
                      {testOutput}
                    </pre>
                  </div>
                )}

                <div className="bg-zinc-950 border border-zinc-800 rounded-md p-3">
                  <div className="text-xs font-semibold text-zinc-300 mb-1.5">
                    FFprobe Stream Inspection Log ({ffprobeLog.length} files)
                  </div>
                  <pre className="text-xs font-mono text-zinc-400 max-h-64 overflow-y-auto whitespace-pre-wrap">
                    {JSON.stringify(ffprobeLog, null, 2)}
                  </pre>
                </div>
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
