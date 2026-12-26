import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import PasswordField from '../ui/PasswordField';
import {
  ChevronDown,
  X,
  Folder,
  FolderOpen,
  File as FileIcon,
  FileText,
  Save,
  Download,
  Upload,
  Trash2,
  RefreshCw,
  GitBranch,
  GitPullRequest,
  Play,
  Terminal,
  FolderPlus,
  FilePlus,
  CloudDownload,
  CloudUpload,
  Loader2,
  ChevronRight,
  ChevronLeft,
  ChevronUp,
  Wrench,
  Code2,
  Copy,
  Pencil,
  MessageSquare,
  Image as ImageIcon,
  Music,
  KeyRound,
  Wand2,
  Maximize2,
  Brush,
  UserRound,
  ScanText,
  FolderUp,
  Zap,
  CheckCircle2,
  Cpu,
  Home,
  MoreHorizontal,
  Plus,
  Package,
} from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { useAuth } from '../../context/AuthContext';
import { api, type RavenMission, type Workspace } from '../../services/api';
import type {
  AiCapability,
  GitLogEntry,
  GitStatusResponse,
  WorkspaceAskMode,
  WorkspaceMode,
  WorkspaceChatSummary,
  WorkspaceFileEntry,
} from '../../types/api';
import { detectLanguage } from '../../lib/editorLanguages';
import {
  buildFacePreservePrompt,
  hasIdentityInstruction,
  FACE_PRESERVE_SUGGESTIONS,
  type FaceCount,
} from '../../lib/facePreserve';
import { CodeEditor } from '../editor/CodeEditor';
import AiCapabilityStrip from './AiCapabilityStrip';
import { MarkdownViewer } from './viewers/MarkdownViewer';
import { MarkdownEditor, type MarkdownEditorHandle } from './viewers/MarkdownEditor';
import { ImageViewer } from './viewers/ImageViewer';
import { MediaViewer } from './viewers/MediaViewer';
import { FilePreview } from './viewers/FilePreview';
import { isPlainText } from '../../lib/filePreview';
import { OfficeEditor, type OfficeEditorHandle } from './viewers/OfficeEditor';
import { ExcelViewer } from './viewers/ExcelViewer';
import { TerminalPane } from './viewers/TerminalPane';
import WorkspaceArtifactsPanel from './WorkspaceArtifactsPanel';
import WorkspaceIntegrationsPanel from './WorkspaceIntegrationsPanel';
import { WorkspaceSecrets } from './WorkspaceSecrets';
import {
  readWorkspaceSession,
  writeWorkspaceSession,
  type WorkspaceSession,
} from './workspaceSession';
import ChatComposer from './chat/ChatComposer';
import WorkspaceChatTab from './chat/WorkspaceChatTab';
import { cn } from '../../lib/utils';
import { useHaptics } from '../../hooks/useHaptics';
import { Capacitor } from '@capacitor/core';
import {
  selectionFromDataTransfer,
  selectionFromFileList,
  uploadSelection,
  type UploadSelection,
} from '../../lib/workspaceUpload';
import type { WorkspaceSyncDirection } from '../../types/api';
import { askText } from '../ui/askText';
import { confirmDialog } from '../ui/confirmDialog';
import { downloadBlobUrl } from '../../lib/artifactKinds';
import { saveBlob } from '../../lib/saveFile';
import BottomSheet from '../ui/BottomSheet';
import { GitPanel } from './GitPanel';
import WorkspaceStudio from './WorkspaceStudio';
import ModePicker from './ModePicker';
import { modeInfo, suggestMode } from '../../lib/workspaceModes';
import WorkspaceLiveMissionPanel from './WorkspaceLiveMissionPanel';
import {
  ImportFromNextcloudModal,
  PullNotesModal,
  SendToNextcloudModal,
} from './WorkspaceTransferModals';
import { PHONE_QUERY, TABLET_QUERY, useMediaQuery } from '../../hooks/useMediaQuery';

interface WorkspaceIDEProps {
  workspace: Workspace;
  onClose: () => void;
  initialPath?: string | null;
  initialView?: View;
  /**
   * The session to restore, already merged from this browser and the server.
   * Optional: without it the browser's own copy is used, so the IDE still
   * works anywhere it is mounted without the sync in front of it.
   */
  initialSession?: WorkspaceSession | null;
}

const PdfViewer = lazy(() => import('./viewers/PdfViewer').then((m) => ({ default: m.PdfViewer })));
const MusicStudio = lazy(() => import('./music/MusicStudio'));

type View = 'explorer' | 'artifacts' | 'git' | 'tools' | 'integrations' | 'chat' | 'terminal';

// A single open editor tab. Text tabs cache their buffer so switching tabs
// preserves edits; image tabs cache an object URL for preview.
interface OpenTab {
  path: string;
  kind: 'text' | 'image' | 'markdown' | 'pdf' | 'docx' | 'xlsx' | 'odf' | 'audio' | 'video' | 'other' | 'terminal' | 'chat';
  content: string;
  imageUrl: string | null;
  blobUrl?: string | null;
  dirty: boolean;
  language: string;
  baseContent: string;
  /** True when the runtime sent only the first 200 KB: never save that buffer. */
  truncated: boolean;
  /** Full-file hash as opened; sent as expected_sha256 on save. */
  baseSha?: string;
  size?: number;
  /** Word and OpenDocument tabs keep their editor while another tab is on the screen; a new number opens the file again. */
  documentKey?: number;
}

/** Files that open to look at and not to change. */
const LOOK_ONLY = /\.(doc|xls|ppt|pptx|odp|zip|jar|epub|apk)$/i;

let documentCount = 0;
const isDocument = (tab: { kind: OpenTab['kind'] } | null | undefined) => tab?.kind === 'docx' || tab?.kind === 'odf';

function formatBytes(n?: number | null): string {
  if (n == null) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** A compact, locale-aware date for the secondary line on phone file rows. */
function formatModified(mtime?: number | null): string {
  if (!mtime) return '';
  const date = new Date(mtime * 1000);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

/** A name inside the folder that is open: it may hold folders, never lead out of it. */
function wrongName(name: string): string | null {
  if (name.startsWith('/') || name.split('/').some((part) => part === '..' || part === '.' || !part.trim())) {
    return 'This name cannot be used';
  }
  return null;
}

function apiErr(e: unknown): string {
  const err = e as {
    response?: { data?: { detail?: string } };
    message?: string;
  };
  return err?.response?.data?.detail || err?.message || 'Unknown error';
}

function isConflict(e: unknown): boolean {
  return (e as { response?: { status?: number } })?.response?.status === 409;
}

/**
 * The rich editor round-trips only the markdown it understands. Anything with
 * a table, footnote or raw HTML would be silently damaged by that round trip,
 * so those files stay in source view.
 */
function canUseRichMarkdown(markdown: string): boolean {
  return !(/^\s*\|.*\|\s*$/m.test(markdown) || /\[\^/.test(markdown) || /<[a-z]/i.test(markdown));
}

const ACTIVITY: { id: View; icon: typeof FolderOpen; label: string }[] = [
  { id: 'explorer', icon: FolderOpen, label: 'Explorer' },
  { id: 'artifacts', icon: Package, label: 'Artifacts' },
  { id: 'git', icon: GitBranch, label: 'Source Control' },
  { id: 'tools', icon: Wrench, label: 'Tools' },
  { id: 'integrations', icon: Cpu, label: 'Alpaca & Hub' },
  { id: 'terminal', icon: Terminal, label: 'Terminal' },
  { id: 'chat', icon: MessageSquare, label: 'Chat' },
];

interface FileCtxMenuItemProps {
  icon: ReactNode;
  label: string;
  onClick: () => void;
  danger?: boolean;
  disabled?: boolean;
  title?: string;
  className?: string;
}

function FileCtxMenuItem({ icon, label, onClick, danger, disabled, title, className }: FileCtxMenuItemProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={cn(
        'w-full flex items-center gap-2 px-3 py-1.5 text-left hover:bg-white/10',
        danger ? 'text-red-400 hover:bg-red-500/10' : 'text-slate-200',
        disabled && 'cursor-not-allowed opacity-40 hover:bg-transparent',
        className,
      )}
    >
      <span className="shrink-0 opacity-70">{icon}</span>
      <span className="truncate">{label}</span>
    </button>
  );
}

export default function WorkspaceIDE({
  workspace,
  onClose,
  initialPath,
  initialView,
  initialSession,
}: WorkspaceIDEProps) {
  // Where the reader left off last time. Read once so the lazy initialisers
  // below can use it; the open files are restored after the first render
  // because re-opening one means fetching it. The caller hands in the merged
  // copy when it has one (this browser vs. the server); otherwise the local
  // copy is all there is.
  const savedSession = useMemo(
    () => initialSession ?? readWorkspaceSession(workspace.id),
    [initialSession, workspace.id],
  );

  const [activeView, setActiveView] = useState<View>(initialView ?? savedSession?.view ?? 'explorer');
  const [terminalOpen, setTerminalOpen] = useState(savedSession?.terminalOpen ?? false);
  const [terminalPosition, setTerminalPosition] = useState<'sidebar' | 'bottom'>(
    savedSession?.terminalPosition ?? 'bottom',
  );
  const [terminalHeight, setTerminalHeight] = useState(savedSession?.terminalHeight ?? 250);

  const startResize = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    const startY = e.clientY;
    const startHeight = terminalHeight;
    
    const onMouseMove = (moveEvent: MouseEvent) => {
      const deltaY = moveEvent.clientY - startY;
      const newHeight = Math.max(100, Math.min(window.innerHeight - 150, startHeight - deltaY));
      setTerminalHeight(newHeight);
    };
    
    const onMouseUp = () => {
      document.removeEventListener('mousemove', onMouseMove);
      document.removeEventListener('mouseup', onMouseUp);
    };
    
    document.addEventListener('mousemove', onMouseMove);
    document.addEventListener('mouseup', onMouseUp);
  }, [terminalHeight]);

  const terminalRedirectHandledRef = useRef(false);

  useEffect(() => {
    if (activeView === 'terminal' && !terminalRedirectHandledRef.current) {
      terminalRedirectHandledRef.current = true;
      setTerminalOpen(true);
    } else if (activeView !== 'terminal') {
      terminalRedirectHandledRef.current = false;
    }
  }, [activeView]);
  const hasGit = useMemo(
    () => workspace.capabilities.some((c) => c === 'git_status' || c === 'git_write' || c.startsWith('git')),
    [workspace.capabilities],
  );

  const [currentPath, setCurrentPath] = useState(savedSession?.currentPath ?? '.');
  const [entries, setEntries] = useState<WorkspaceFileEntry[]>([]);
  const [loadingFiles, setLoadingFiles] = useState(false);

  // Right-click context menu for the Explorer file pane. `entry` is null for
  // pane-level actions (new file/folder, upload, refresh) invoked on empty space.
  const [ctxMenu, setCtxMenu] = useState<{ x: number; y: number; entry: WorkspaceFileEntry | null } | null>(null);

  // Phones have no right-click and no room for six toolbar icons, so the same
  // actions live in bottom sheets: the folder's own actions, one row's actions,
  // and the open file's overflow actions.
  const isPhone = useMediaQuery(PHONE_QUERY);
  const isTablet = useMediaQuery(TABLET_QUERY);
  const workspacePropPrivacy: 'private' | 'dev' = workspace.privacy === 'dev' ? 'dev' : 'private';
  const [privacyOverride, setPrivacyOverride] = useState<{
    workspaceId: string;
    sourcePrivacy: 'private' | 'dev';
    privacy: 'private' | 'dev';
  } | null>(null);
  const workspacePrivacy: 'private' | 'dev' =
    privacyOverride &&
    privacyOverride.workspaceId === workspace.id &&
    privacyOverride.sourcePrivacy === workspacePropPrivacy
      ? privacyOverride.privacy
      : workspacePropPrivacy;
  const [layoutMode, setLayoutMode] = useState<'chat' | 'ide'>('ide');
  const [tabletDrawerOpen, setTabletDrawerOpen] = useState(false);

  // What the workspace is used for. It only decides which tools come first, so
  // changing it touches no file, chat, tab or terminal.
  const [chosenMode, setChosenMode] = useState(workspace.mode ?? null);
  const [pickingMode, setPickingMode] = useState(false);
  const [musicOpen, setMusicOpen] = useState(false);
  const { data: likelyMode } = useQuery({
    queryKey: ['workspace-likely-mode', workspace.id],
    queryFn: async () => {
      const list = await api.listWorkspaceFiles(workspace.id, '.', true, 3, { max_entries: 200, include_dirs: false });
      return suggestMode((list.entries ?? []).map((entry) => entry.path));
    },
    enabled: chosenMode === null,
    staleTime: Infinity,
  });
  const mode = modeInfo(chosenMode ?? likelyMode);
  // On a phone it takes the place of Git, which only a mode somebody chose may do.
  const barAction = chosenMode ? mode.main : undefined;
  const queryClient = useQueryClient();
  const chooseMode = async (next: WorkspaceMode) => {
    const before = chosenMode;
    setPickingMode(false);
    setChosenMode(next);
    try {
      await api.setWorkspaceMode(workspace.id, next);
      void queryClient.invalidateQueries({ queryKey: ['workspaces'] });
    } catch (e: unknown) {
      setChosenMode(before);
      toast.error(`The mode could not be saved: ${apiErr(e)}`);
    }
  };
  const {
    data: integrationsData,
    isFetching: integrationsLoading,
    refetch: refetchIntegrations,
  } = useQuery({
    queryKey: ['workspace-integrations', workspace.id, workspacePrivacy],
    queryFn: () => api.getWorkspaceIntegrations(workspace.id),
    placeholderData: (previousData) => previousData,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const integrations = integrationsData ?? null;
  const [selectedModel, setSelectedModel] = useState('');

  const loadIntegrations = useCallback(async () => {
    await refetchIntegrations();
  }, [refetchIntegrations]);

  useEffect(() => {
    if (activeView === 'integrations') {
      void loadIntegrations();
    }
  }, [activeView, loadIntegrations]);
  const [phoneSheet, setPhoneSheet] = useState<'folder' | 'row' | 'editor' | 'workspace' | null>(null);
  const [sheetEntry, setSheetEntry] = useState<WorkspaceFileEntry | null>(null);
  const [pullNotesOpen, setPullNotesOpen] = useState(false);
  const [importNextcloudOpen, setImportNextcloudOpen] = useState(false);
  const [sendToNextcloudPath, setSendToNextcloudPath] = useState<string | null>(null);
  const [origins, setOrigins] = useState<Record<string, { source_kind: 'nextcloud' | 'note'; source_path: string; imported_at?: string }>>({});
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  const breadcrumbRef = useRef<HTMLDivElement | null>(null);

  // Tabbed editors: many files can be open at once; `activeTab` is the focused path.
  const [tabs, setTabs] = useState<OpenTab[]>([]);
  const [activeTab, setActiveTab] = useState<string | null>(null);
  const [showSecrets, setShowSecrets] = useState(false);
  // Phones show one full-width pane at a time. The desktop layout ignores this
  // and keeps the rail, sidebar and editor side by side.
  const [mobilePane, setMobilePane] = useState<'panel' | 'editor' | 'terminal'>('panel');
  const [saving, setSaving] = useState(false);

  const [gitStatus, setGitStatus] = useState<GitStatusResponse | null>(null);
  const [gitLog, setGitLog] = useState<GitLogEntry[]>([]);
  const [commitMsg, setCommitMsg] = useState('');
  const [gitBusy, setGitBusy] = useState(false);
  const [branches, setBranches] = useState<string[]>([]);
  const [branchBusy, setBranchBusy] = useState(false);
  // A workspace may have the git capability but not actually be a git repo on
  // disk (e.g. the default user workspace). Gate actions on a real repo so we
  // don't surface scary errors for non-repo workspaces.
  const gitEnabled = hasGit && gitStatus?.is_git_repo !== false;

  // In-editor diff view (replaces the cramped side-panel <pre>).
  const [showDiff, setShowDiff] = useState(false);
  const [diffText, setDiffText] = useState('');

  // Editor power features: VIM keybindings, validation/problems panel, format.
  const [vimMode, setVimMode] = useState(false);
  const [problems, setProblems] = useState<{ open: boolean; text: string; count: number }>({
    open: false,
    text: '',
    count: 0,
  });

  const user = useAuth().user;
  const isAdmin = Boolean(user?.is_admin || user?.family_role === 'father' || user?.username === 'default');
  const [showFlashModal, setShowFlashModal] = useState(false);
  const [flashDevice, setFlashDevice] = useState('');
  const [flashPath, setFlashPath] = useState('');
  const [flashPassword, setFlashPassword] = useState('');
  const [flashing, setFlashing] = useState(false);

  const { data: esphomeDevs } = useQuery({
    queryKey: ['esphome-devices-ws'],
    queryFn: () => api.getEsphomeDevices(),
    enabled: isAdmin,
    retry: false,
  });

  // Root-relative file path -> short git status letter (M/?/A/D/...). Used to
  // badge files with uncommitted changes in the explorer file chooser.
  const modifiedPaths = useMemo(() => {
    const m = new Map<string, string>();
    for (const line of gitStatus?.porcelain ?? []) {
      if (line.length < 4 || line.startsWith('## ')) continue;
      const x = line[0];
      const y = line[1];
      let path = line.slice(3);
      if (path.includes(' -> ')) path = path.split(' -> ')[1];
      const letter = x !== ' ' ? x : y;
      if (letter === ' ') continue;
      m.set(path, letter === '?' ? '?' : letter === 'M' ? 'M' : letter === 'A' ? 'A' : letter === 'D' ? 'D' : letter === 'R' ? 'R' : letter === 'U' ? 'U' : 'M');
    }
    return m;
  }, [gitStatus]);

  const refreshOrigins = useCallback(async () => {
    try {
      const res = await api.getNextcloudOrigins(workspace.id);
      const raw = (res?.origins ?? {}) as Record<string, unknown>;
      const next: Record<string, { source_kind: 'nextcloud' | 'note'; source_path: string; imported_at?: string }> = {};
      for (const [key, value] of Object.entries(raw)) {
        if (!value || typeof value !== 'object') continue;
        const v = value as { source_kind?: unknown; source_path?: unknown; imported_at?: unknown };
        if ((v.source_kind === 'nextcloud' || v.source_kind === 'note') && typeof v.source_path === 'string') {
          next[key] = {
            source_kind: v.source_kind,
            source_path: v.source_path,
            imported_at: typeof v.imported_at === 'string' ? v.imported_at : undefined,
          };
        }
      }
      setOrigins(next);
    } catch {
      // Origins are best-effort metadata; file browsing still works without them.
    }
  }, [workspace.id]);

  const loadDir = useCallback(
    async (path: string): Promise<boolean> => {
      setLoadingFiles(true);
      try {
        const res = await api.listWorkspaceFiles(workspace.id, path, false, 1);
        const list: WorkspaceFileEntry[] = res?.entries ?? [];
        list.sort((a, b) => Number(b.is_dir) - Number(a.is_dir) || a.name.localeCompare(b.name));
        setEntries(list);
        setCurrentPath(path);
        void refreshOrigins();
        return true;
      } catch (e: unknown) {
        toast.error(`Failed to list files: ${apiErr(e)}`);
        return false;
      } finally {
        setLoadingFiles(false);
      }
    },
    [workspace.id, refreshOrigins],
  );

  const refreshGit = useCallback(async () => {
    if (!hasGit) return;
    setGitBusy(true);
    try {
      const [st, log] = await Promise.all([
        api.workspaceGitStatus(workspace.id),
        api.workspaceGitLog(workspace.id, 15),
      ]);
      setGitStatus(st);
      setGitLog(log?.entries ?? []);
    } catch (e: unknown) {
      toast.error(`Git status failed: ${apiErr(e)}`);
    } finally {
      setGitBusy(false);
    }
  }, [hasGit, workspace.id]);

  const refreshBranches = useCallback(async () => {
    if (!hasGit) return;
    try {
      const res = await api.workspaceGitBranches(workspace.id);
      setBranches(res?.local ?? []);
    } catch {
      /* branches optional */
    }
  }, [hasGit, workspace.id]);

  const switchBranch = useCallback(
    async (branch: string, create = false) => {
      if (!branch) return;
      setBranchBusy(true);
      try {
        await api.workspaceGitCheckout(workspace.id, branch, create);
        toast.success(`Switched to ${branch}`);
        await Promise.all([loadDir('.'), refreshGit(), refreshBranches()]);
      } catch (e: unknown) {
        toast.error(`Checkout failed: ${apiErr(e)}`);
      } finally {
        setBranchBusy(false);
      }
    },
    [workspace.id, loadDir, refreshGit, refreshBranches],
  );

  const [toolOutput, setToolOutput] = useState('');
  const [toolBusy, setToolBusy] = useState(false);

  const [missions, setMissions] = useState<RavenMission[]>([]);
  const [missionsLoading, setMissionsLoading] = useState(false);
  const [showLiveMission, setShowLiveMission] = useState(false);
  const [refineInput, setRefineInput] = useState('');
  const [refineBusy, setRefineBusy] = useState(false);
  // Workspace chats: each opens as a tab (`chat:<id>`) and keeps its own turn running.
  const [chats, setChats] = useState<WorkspaceChatSummary[]>([]);
  const [chatsLoading, setChatsLoading] = useState(false);
  const [runningChats, setRunningChats] = useState<Set<string>>(() => new Set());
  // A chat started from the sidebar sends its first message once its tab is open.
  const [pendingChatMessages, setPendingChatMessages] = useState<Record<string, { message: string; mode: WorkspaceAskMode }>>({});
  const haptics = useHaptics();

  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const [uploadProgress, setUploadProgress] = useState<{ sent: number; total: number } | null>(null);
  const [dropActive, setDropActive] = useState(false);
  const dragDepth = useRef(0);
  // Folder picking needs webkitdirectory, which native WebViews do not honour
  // (they open the plain file picker); there, multi-file upload is the path.
  const canPickFolders = useMemo(
    () => !Capacitor.isNativePlatform() && typeof document !== 'undefined' && 'webkitdirectory' in document.createElement('input'),
    [],
  );
  const usesNextcloud = workspace.sync_mode === 'nextcloud' || workspace.sync_mode === 'git_and_nextcloud';
  // The outcome of a sync run from this pane; until then, what the server last recorded.
  const [localSync, setSyncInfo] = useState<{ at: string; status: string; error: string | null } | null>(null);
  const syncInfo = localSync ?? {
    at: workspace.last_sync_at ?? null,
    status: workspace.last_sync_status ?? null,
    error: workspace.last_sync_error ?? null,
  };

  useEffect(() => {
    void (async () => {
      // Return to the folder they left, and fall back to the root if it has
      // gone -- loadDir has already said why by then, so an empty pane is never
      // left pointing at a folder that is not there.
      const wanted = savedSession?.currentPath ?? '.';
      const opened = await loadDir(wanted);
      if (!opened && wanted !== '.') await loadDir('.');
      await refreshGit();
      await refreshBranches();
    })();
  }, [loadDir, refreshGit, refreshBranches, savedSession]);

  const [imageModels, setImageModels] = useState<string[]>([]);
  const [sdModel, setSdModel] = useState('');
  const [sdPrompt, setSdPrompt] = useState('');
  const [sdBusy, setSdBusy] = useState(false);
  const [sdSize, setSdSize] = useState('');
  // Donor face for a swap: the photo whose face is copied onto the open image.
  // A swap is a two-image edit, so this is required before the action can run.
  const [faceDonor, setFaceDonor] = useState('');
  // Face-preserving generate: describe a NEW scene for the people in the open photo.
  const [faceKeepScene, setFaceKeepScene] = useState('');
  const [faceKeepCount, setFaceKeepCount] = useState<FaceCount>('auto');
  const [ocrBusy, setOcrBusy] = useState(false);
  const [ocrResult, setOcrResult] = useState<{ full_text?: string; headline?: string; subtext?: string; badge?: string } | null>(null);

  const RESTYLE_PRESETS = useMemo(
    () => [
      { label: 'Vintage 1970s', prompt: 'Convert this photograph to a 1970s vintage look: faded sepia tones, yellowed aged paper, worn and cracked paint, scratches and dust, an old faded photograph. Keep the composition, layout and all text content exactly the same and fully readable.' },
      { label: 'Sepia', prompt: 'Restyle this photograph with a classic sepia tone: warm brown monochrome, soft faded blacks, gentle highlights. Keep the composition, layout and all text content exactly the same and fully readable.' },
      { label: 'Film grain', prompt: 'Give this photograph an analog film look: visible film grain, slightly faded colors, subtle halation and vignette. Keep the composition, layout and all text content exactly the same and fully readable.' },
      { label: 'Polaroid', prompt: 'Restyle this photograph like an old polaroid picture: slightly faded and desaturated colors, soft warm tint, gentle vignette, analog print feel. Keep the composition, layout and all text content exactly the same and fully readable.' },
      { label: 'Black & white', prompt: 'Convert this photograph to classic black and white film: rich grayscale tones, soft film grain, good contrast. Keep the composition, layout and all text content exactly the same and fully readable.' },
    ],
    [],
  );

  const isImagePath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(p);
  }, []);

  const isAudioPath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.(mp3|wav|ogg|oga|opus|flac|aac|m4a|wma|aiff|aif)$/i.test(p);
  }, []);

  const isVideoPath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.(mp4|m4v|mov|mkv|webm|avi|wmv|mpg|mpeg|mts|m2ts)$/i.test(p);
  }, []);

  const isMarkdownPath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.(md|markdown|mdx)$/i.test(p);
  }, []);

  const isPdfPath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.pdf$/i.test(p);
  }, []);

  const isDocxPath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.docx$/i.test(p);
  }, []);

  const isExcelPath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.(xlsx|csv|ods)$/i.test(p);
  }, []);

  const isOdfPath = useCallback((p: string | null): boolean => {
    if (!p) return false;
    return /\.odt$/i.test(p);
  }, []);

  const baseDirOf = useCallback((path: string) => {
    if (path === '.' || !path.includes('/')) return '';
    return path.replace(/\/$/, '') + '/';
  }, []);

  const loadImageModels = useCallback(async () => {
    try {
      const res = await api.listImageModels();
      const models = Array.isArray(res?.models) ? res.models : [];
      setImageModels(models);
      if (models.length && !sdModel) setSdModel(models[0]);
    } catch {
      /* models optional */
    }
  }, [sdModel]);

  // Reachability of the AI tools, as opposed to what is merely installed.
  // react-query rather than local state: this is server data with a natural
  // cache key, and it owns the fetching so the mount path sets no state
  // synchronously. Not polled on a timer -- a stale "ready" is precisely the
  // failure this exists to prevent, so it is checked on demand instead.
  const { data: aiCapsData, isFetching: aiCapsLoading, refetch: refetchAiCaps } = useQuery({
    queryKey: ['ai-capabilities'],
    queryFn: () => api.getAiCapabilities(),
    staleTime: 60_000,
    retry: false,
  });
  const aiCaps: AiCapability[] = useMemo(
    () => (Array.isArray(aiCapsData?.capabilities) ? aiCapsData.capabilities : []),
    [aiCapsData],
  );

  const swapCap = useMemo(
    () => aiCaps.find((c) => c.key === 'face_swap') ?? null,
    [aiCaps],
  );
  // Only a confirmed "no" disables the control. Unconfirmed must stay usable,
  // or a first-time user could never discover whether their backend supports it.
  const swapBlocked = swapCap?.available === false;

  const active = useMemo(() => tabs.find((t) => t.path === activeTab) ?? null, [tabs, activeTab]);
  const language = active && active.kind === 'text' ? active.language : 'plaintext';

  // Opening a file or chat tab is a request to look at it, so a phone switches
  // straight to the editor pane and a tablet puts the panel over it away.
  // Navigating back to Files does not re-run this
  // because the active tab has not changed.
  useEffect(() => {
    if (activeTab) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the pane follows the tab
      setMobilePane('editor');
      setTabletDrawerOpen(false);
    }
  }, [activeTab]);

  // The soft keyboard covers the bottom navigation; hiding it keeps the
  // composer at the bottom of what is actually visible.
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const update = () => setKeyboardOpen(viewport.height < window.innerHeight * 0.8);
    update();
    viewport.addEventListener('resize', update);
    viewport.addEventListener('scroll', update);
    return () => {
      viewport.removeEventListener('resize', update);
      viewport.removeEventListener('scroll', update);
    };
  }, []);

  // Breadcrumbs are a path, so the interesting part is the end. On a phone the
  // row scrolls to the current folder whenever it changes.
  useEffect(() => {
    if (!isPhone) return;
    const el = breadcrumbRef.current;
    if (el) el.scrollLeft = el.scrollWidth;
  }, [currentPath, isPhone]);

  // Open a file from the explorer. Directories recurse into the listing; files
  // open a (new) tab without re-fetching if already open.
  /** Read a file and make the tab for it. `asText` opens a table as plain text. */
  const readTab = useCallback(
    async (path: string, asText = false): Promise<OpenTab> => {
      const blank = { path, content: '', imageUrl: null, dirty: false, language: 'plaintext', baseContent: '', truncated: false };
      const media: OpenTab['kind'] | null = asText
        ? null
        : isImagePath(path) ? 'image'
        : isAudioPath(path) ? 'audio'
        : isVideoPath(path) ? 'video'
        : isPdfPath(path) ? 'pdf'
        : isDocxPath(path) ? 'docx'
        : isOdfPath(path) ? 'odf'
        : isExcelPath(path) ? 'xlsx'
        : LOOK_ONLY.test(path) ? 'other'
        : null;
      if (media) {
        const url = URL.createObjectURL(await api.fetchWorkspaceFileRaw(workspace.id, path));
        return media === 'image' ? { ...blank, kind: media, imageUrl: url } : { ...blank, kind: media, blobUrl: url, documentKey: (documentCount += 1) };
      }
      const res = await api.readWorkspaceFile(workspace.id, path);
      const content = typeof res?.content === 'string' ? res.content : '';
      const truncated = res?.truncated === true;
      // Saving a file that is no text would damage it, so it opens to look at and not to change.
      if (/[\0\uFFFD]/.test(content)) {
        const raw = await api.fetchWorkspaceFileRaw(workspace.id, path);
        if (!isPlainText(await raw.arrayBuffer())) return { ...blank, kind: 'other', blobUrl: URL.createObjectURL(raw) };
      }
      const markdown = isMarkdownPath(path);
      return {
        ...blank,
        kind: markdown ? 'markdown' : 'text',
        language: markdown ? 'markdown' : detectLanguage(path),
        content,
        baseContent: content,
        truncated,
        baseSha: truncated ? undefined : res?.sha256 ?? undefined,
        size: res?.size,
      };
    },
    [workspace.id, isImagePath, isAudioPath, isVideoPath, isMarkdownPath, isPdfPath, isDocxPath, isExcelPath, isOdfPath],
  );

  const openChatTab = useCallback((chatId: string, title = 'Chat') => {
    const path = `chat:${chatId}`;
    setTabs((prev) =>
      prev.some((t) => t.path === path)
        ? prev
        : [...prev, { path, kind: 'chat', content: title, imageUrl: null, dirty: false, language: 'plaintext', baseContent: '', truncated: false }],
    );
    setActiveTab(path);
    // On a tablet the side panel lies over the chat: it has done its work once a chat is open.
    setTabletDrawerOpen(false);
  }, []);

  // What the person chose last. A file that takes long to load must not jump in front of it.
  const chosenRef = useRef('');
  useEffect(() => { if (activeTab) chosenRef.current = activeTab; }, [activeTab]);

  /** Open a file by its path. `quiet` is for files opened by themselves, not by the person. */
  const openByPath = useCallback(
    async (path: string, quiet = false) => {
      chosenRef.current = path;
      if (tabs.some((t) => t.path === path)) {
        setActiveTab(path);
        return;
      }
      if (path.startsWith('chat:')) {
        openChatTab(path.slice('chat:'.length));
        return;
      }
      try {
        const tab = await readTab(path);
        // Two quick taps both get here: only the first makes a tab.
        setTabs((prev) => (prev.some((t) => t.path === path) ? prev : [...prev, tab]));
        if (chosenRef.current === path) setActiveTab(path);
        if (tab.kind === 'image') await loadImageModels();
      } catch (e: unknown) {
        if (!quiet) toast.error(`Could not open ${path.split('/').pop()}: ${apiErr(e)}`);
      }
    },
    [tabs, openChatTab, readTab, loadImageModels],
  );

  const openFile = useCallback(
    async (entry: WorkspaceFileEntry) => {
      if (entry.is_dir) {
        await loadDir(entry.path);
        return;
      }
      await openByPath(entry.path);
      // On a tablet the list lies over the file that was just opened.
      setTabletDrawerOpen(false);
    },
    [loadDir, openByPath],
  );

  /** A .csv shown as a table, opened again as the text it is, so it can be changed. */
  const editTableAsText = useCallback(
    async (path: string) => {
      try {
        const tab = await readTab(path, true);
        setTabs((prev) => prev.map((t) => (t.path === path ? tab : t)));
      } catch (e: unknown) {
        toast.error(`Could not open ${path.split('/').pop()}: ${apiErr(e)}`);
      }
    },
    [readTab],
  );

  // Open a file programmatically on mount (e.g. an artifact from the
  // Workspaces page). Runs once per (workspace, initialPath) pair.
  const initialPathHandledRef = useRef<string | null>(null);
  const documentEditorsRef = useRef(new Map<number, OfficeEditorHandle>());
  const markdownEditorRef = useRef<MarkdownEditorHandle | null>(null);
  const [mdRichPaths, setMdRichPaths] = useState<Record<string, boolean>>({});
  useEffect(() => {
    if (!initialPath || initialPathHandledRef.current === initialPath) return;
    initialPathHandledRef.current = initialPath;
    void (async () => {
      const dir = baseDirOf(initialPath) || '.';
      await Promise.all([loadDir(dir), openByPath(initialPath)]);
    })();
  }, [workspace.id, initialPath, baseDirOf, loadDir, openByPath]);

  // Re-open the files they had open. Every tab is re-read, which is what
  // opening it would do, and an unsaved buffer is then laid back on top of the
  // freshly read file so the typed text survives and "modified" still means
  // modified rather than comparing against nothing.
  const sessionRestoredRef = useRef(false);
  useEffect(() => {
    if (sessionRestoredRef.current) return;
    sessionRestoredRef.current = true;
    if (!savedSession || savedSession.tabs.length === 0) return;
    void (async () => {
      for (const tab of savedSession.tabs) {
        await openByPath(tab.path, true);
      }
      for (const tab of savedSession.tabs) {
        if (tab.content === undefined) continue;
        setTabs((prev) =>
          prev.map((open) =>
            open.path === tab.path && !isDocument(open) ? { ...open, content: tab.content as string, dirty: true } : open,
          ),
        );
      }
      if (savedSession.activeTab) setActiveTab(savedSession.activeTab);
    })();
  }, [openByPath, savedSession]);

  // Save the session as it changes, so leaving the workspace -- by navigating
  // away or by closing the IDE -- always leaves the latest state behind.
  const sessionSnapshot = useMemo<WorkspaceSession>(
    () => ({
      view: activeView,
      currentPath,
      terminalOpen,
      terminalPosition,
      terminalHeight,
      activeTab,
      tabs: tabs
        .filter((tab) => tab.kind !== 'terminal')
        .map((tab) => ({
          path: tab.path,
          kind: tab.kind,
          // The words of a Word document live in its editor, not here.
          dirty: tab.dirty && !isDocument(tab),
          ...(tab.dirty && !isDocument(tab) ? { content: tab.content, language: tab.language } : {}),
        })),
    }),
    [activeView, currentPath, terminalOpen, terminalPosition, terminalHeight, activeTab, tabs],
  );
  const sessionSavedRef = useRef(false);
  const pendingSessionRef = useRef<WorkspaceSession | null>(null);
  const sessionTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Send the newest session to the server, cancelling any wait in progress.
  // Called on a short delay so typing does not produce a request per keystroke,
  // and again on the way out so the last edit is not the one that is lost.
  const flushSession = useCallback(() => {
    if (sessionTimerRef.current) {
      clearTimeout(sessionTimerRef.current);
      sessionTimerRef.current = null;
    }
    const pending = pendingSessionRef.current;
    pendingSessionRef.current = null;
    if (!pending) return;
    void api
      .putWorkspaceSession(workspace.id, pending as unknown as Record<string, unknown>)
      .catch((error) => {
        console.warn('[workspace] could not save the session to the server:', error);
      });
  }, [workspace.id]);

  useEffect(() => {
    // The first pass is skipped so the empty render before the restore lands
    // cannot overwrite the tabs that are about to be put back.
    if (!sessionSavedRef.current) {
      sessionSavedRef.current = true;
      return;
    }
    writeWorkspaceSession(workspace.id, sessionSnapshot);
    pendingSessionRef.current = sessionSnapshot;
    if (sessionTimerRef.current) clearTimeout(sessionTimerRef.current);
    sessionTimerRef.current = setTimeout(flushSession, 800);
  }, [workspace.id, sessionSnapshot, flushSession]);

  // Leaving is the moment the session matters most: flush instead of waiting
  // out the delay, so closing the IDE right after an edit still saves it.
  useEffect(() => flushSession, [flushSession]);

  // Revoke all blob/image URLs on unmount to prevent memory leaks.
  // Uses a ref updated in an effect so cleanup always sees the current tabs.
  const tabsRef = useRef<OpenTab[]>([]);
  useEffect(() => { tabsRef.current = tabs; }, [tabs]);
  useEffect(() => {
    return () => {
      const currentTabs = tabsRef.current;
      currentTabs.forEach((t) => {
        if (t.imageUrl) URL.revokeObjectURL(t.imageUrl);
        if (t.blobUrl) URL.revokeObjectURL(t.blobUrl);
      });
    };
  }, []);

  // Text tabs come back from the saved session; the words of a document only live in this window.
  const documentsUnsaved = tabs.some((t) => t.dirty && isDocument(t));
  useEffect(() => {
    if (!documentsUnsaved) return undefined;
    const ask = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener('beforeunload', ask);
    return () => window.removeEventListener('beforeunload', ask);
  }, [documentsUnsaved]);

  // Close a tab (confirm if it has unsaved edits). Revokes image object URLs.
  const closeTab = useCallback(
    async (path: string) => {
      const tab = tabs.find((t) => t.path === path);
      if (tab?.dirty && !(await confirmDialog({ title: 'Discard your changes?', body: `Discard unsaved changes to ${path}?`, confirmLabel: 'Discard', danger: true }))) return;
      if (tab?.imageUrl) URL.revokeObjectURL(tab.imageUrl);
      if (tab?.blobUrl) URL.revokeObjectURL(tab.blobUrl);
      documentEditorsRef.current.get(tab?.documentKey ?? 0)?.discard();
      setTabs((prev) => {
        const idx = prev.findIndex((t) => t.path === path);
        const next = prev.filter((t) => t.path !== path);
        if (activeTab === path) {
          setActiveTab(next.length ? next[Math.min(idx, next.length - 1)].path : null);
        }
        return next;
      });
    },
    [tabs, activeTab],
  );

  // Drop every tab at or under a deleted path (a folder delete closes its
  // children too), revoking preview URLs and moving the active tab if needed.
  const removeTabsUnder = useCallback(
    (path: string) => {
      const under = (p: string) => p === path || p.startsWith(`${path}/`);
      tabsRef.current.filter((t) => under(t.path)).forEach((t) => {
        if (t.imageUrl) URL.revokeObjectURL(t.imageUrl);
        if (t.blobUrl) URL.revokeObjectURL(t.blobUrl);
        documentEditorsRef.current.get(t.documentKey ?? 0)?.discard();
      });
      setTabs((prev) => {
        const idx = prev.findIndex((t) => under(t.path));
        const next = prev.filter((t) => !under(t.path));
        if (activeTab && under(activeTab)) {
          setActiveTab(next.length ? next[Math.min(idx, next.length - 1)].path : null);
        }
        return next;
      });
      setMdRichPaths((prev) => Object.fromEntries(Object.entries(prev).filter(([p]) => !under(p))));
    },
    [activeTab],
  );

  const onEditorChange = useCallback(
    (value: string | undefined) => {
      const val = value ?? '';
      setTabs((prev) =>
        prev.map((t) => (t.path === activeTab ? { ...t, content: val, dirty: val !== t.baseContent } : t)),
      );
    },
    [activeTab],
  );

  // Save a Word or OpenDocument tab through its editor. False when it could not be saved.
  const saveDocumentTab = useCallback(async (path?: string): Promise<boolean> => {
    const tab = path ? tabsRef.current.find((t) => t.path === path) : active;
    const editor = documentEditorsRef.current.get(tab?.documentKey ?? 0);
    if (!editor) return false;
    setSaving(true);
    try {
      return await editor.save();
    } finally {
      setSaving(false);
    }
  }, [active]);

  const documentChanged = useCallback((key: number, dirty: boolean) => {
    setTabs((prev) => (prev.some((t) => t.documentKey === key && t.dirty !== dirty)
      ? prev.map((t) => (t.documentKey === key ? { ...t, dirty } : t)) : prev));
  }, []);

  // From now on "Download" gives the saved file, not the one that was opened.
  const documentSaved = useCallback((key: number, file: Blob) => {
    const old = tabsRef.current.find((t) => t.documentKey === key)?.blobUrl;
    const blobUrl = URL.createObjectURL(file);
    setTabs((prev) => prev.map((t) => (t.documentKey === key ? { ...t, blobUrl } : t)));
    if (old) URL.revokeObjectURL(old);
  }, []);

  /**
   * One guarded write path for text and markdown (source or rich). The hash
   * from the read is sent with every save; a 409 lets the person reload their
   * text (copied to the clipboard first), overwrite, or cancel.
   */
  const saveFile = useCallback(
    async (overrideContent?: string, pathOverride?: string): Promise<boolean> => {
      const pathToSave = pathOverride ?? active?.path;
      if (!pathToSave) return false;
      const tab = tabsRef.current.find((t) => t.path === pathToSave) ?? (active?.path === pathToSave ? active : undefined);
      if (!tab || (tab.kind !== 'text' && tab.kind !== 'markdown')) return false;
      if (tab.truncated) {
        toast.error('Only the first 200 KB is loaded. Download the full file instead of saving it.');
        return false;
      }
      // The render's `active` can be newer than the effect-synced ref; never
      // save an older buffer just because the ref has not caught up yet.
      const latest = active?.path === pathToSave ? active : tab;
      const content = overrideContent ?? latest.content;
      if (overrideContent === undefined && !latest.dirty) return false;

      const write = async (expectedSha?: string) => {
        const res = await api.writeWorkspaceFile(workspace.id, pathToSave, content, expectedSha);
        setTabs((prev) =>
          prev.map((t) =>
            t.path === pathToSave
              ? { ...t, content, baseContent: content, dirty: false, baseSha: res?.sha256 ?? t.baseSha }
              : t,
          ),
        );
        toast.success(`Saved ${pathToSave}`);
      };

      setSaving(true);
      try {
        try {
          await write(tab.baseSha);
        } catch (e: unknown) {
          if (!isConflict(e)) throw e;
          const choice = await confirmDialog({
            title: 'This file changed since you opened it',
            body: `${pathToSave} changed on disk after you opened it. Reload copies your text to the clipboard first; Overwrite replaces the newer file.`,
            choices: [
              { label: 'Reload', value: 'reload' },
              { label: 'Overwrite', value: 'overwrite', danger: true },
            ],
          });
          if (choice === 'overwrite') {
            await write(undefined);
          } else if (choice === 'reload') {
            let copied = false;
            try {
              if (navigator.clipboard) {
                await navigator.clipboard.writeText(content);
                copied = true;
              }
            } catch {
              // Clipboard access can be blocked; still reload as requested.
            }
            const fresh = await api.readWorkspaceFile(workspace.id, pathToSave);
            const freshContent = typeof fresh?.content === 'string' ? fresh.content : '';
            if (pathToSave === active?.path && tab.kind === 'markdown' && mdRichPaths[pathToSave] && markdownEditorRef.current) {
              markdownEditorRef.current.reload(freshContent);
            }
            setTabs((prev) =>
              prev.map((t) =>
                t.path === pathToSave
                  ? {
                      ...t,
                      content: freshContent,
                      baseContent: freshContent,
                      dirty: false,
                      baseSha: fresh?.sha256 ?? undefined,
                      truncated: fresh?.truncated === true,
                      size: fresh?.size,
                    }
                  : t,
              ),
            );
            toast.success(
              copied
                ? `Copied your version to the clipboard and reloaded ${pathToSave}`
                : `Reloaded ${pathToSave} (clipboard unavailable  -  your version was not copied)`,
            );
          } else {
            return false;
          }
        }
        return true;
      } catch (e: unknown) {
        toast.error(`Save failed: ${apiErr(e)}`);
        return false;
      } finally {
        setSaving(false);
      }
    },
    [active, mdRichPaths, workspace.id],
  );

  // Rich -> source must not drop the last 300 ms of typing: flush the rich DOM
  // into the tab buffer before the editor is swapped out.
  const toggleMarkdownRich = useCallback(async () => {
    if (!active || active.kind !== 'markdown' || active.truncated) return;
    if (mdRichPaths[active.path] && markdownEditorRef.current) await markdownEditorRef.current.flush();
    setMdRichPaths((prev) => ({ ...prev, [active.path]: !(prev[active.path] ?? false) }));
  }, [active, mdRichPaths]);

  const richBlockReason =
    active?.kind === 'markdown' && active.truncated
      ? 'Only the first 200 KB is loaded'
      : active?.kind === 'markdown' && !mdRichPaths[active.path] && !canUseRichMarkdown(active.content)
        ? 'Rich editing would lose tables/footnotes in this file'
        : undefined;

  // Run the workspace linter against the active file and surface the results
  // in a VSCode-style Problems panel at the bottom of the editor.
  const validateFile = useCallback(async () => {
    if (!active || active.kind !== 'text') return;
    setProblems((p) => ({ ...p, open: true, text: 'Running validation...', count: 0 }));
    try {
      const res = await api.workspaceLint({ workspace_id: workspace.id, path: active.path });
      const text = res?.output ?? JSON.stringify(res);
      const count = (text.match(/error|warning|issue|❌|⚠️/gi) ?? []).length;
      setProblems({ open: true, text, count });
      if (count === 0) toast.success(`No issues found in ${active.path}`);
    } catch (e: unknown) {
      setProblems({ open: true, text: `Validation failed: ${apiErr(e)}`, count: 0 });
    }
  }, [active, workspace.id]);

  // Ctrl/Cmd+S saves the active tab.
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        void (isDocument(active) ? saveDocumentTab() : saveFile());
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [saveFile, saveDocumentTab, active]);

  const downloadFile = useCallback(async () => {
    if (!active || (active.kind !== 'text' && active.kind !== 'markdown')) return;
    let useBuffer = false;
    if (active.dirty) {
      const choice = await confirmDialog({
        title: 'Download which version?',
        body: 'Download your unsaved version or the saved file?',
        choices: [
          { label: 'Unsaved version', value: 'unsaved' },
          { label: 'Saved file', value: 'saved' },
        ],
      });
      if (choice === false) return;
      useBuffer = choice === 'unsaved';
    }
    try {
      // Never download a truncated in-memory buffer: it would silently lose
      // everything past the first 200 KB.
      const blob = useBuffer
        ? new Blob([active.content], { type: 'text/plain;charset=utf-8' })
        : await api.fetchWorkspaceFileRaw(workspace.id, active.path);
      await saveBlob(blob, active.path);
    } catch (e: unknown) {
      toast.error(`Download failed: ${apiErr(e)}`);
    }
  }, [active, workspace.id]);

  const downloadImage = useCallback(async () => {
    if (!active || active.kind !== 'image') return;
    try {
      const blob = await api.fetchWorkspaceFileRaw(workspace.id, active.path);
      await saveBlob(blob, active.path);
    } catch (e: unknown) {
      toast.error(`Download failed: ${apiErr(e)}`);
    }
  }, [active, workspace.id]);

  const deleteEntry = useCallback(
    async (entry: WorkspaceFileEntry) => {
      if (!(await confirmDialog({ title: 'Delete this file?', body: `Delete ${entry.path}? This cannot be undone.`, confirmLabel: 'Delete', danger: true }))) return;
      try {
        await api.deleteWorkspaceFile(workspace.id, entry.path);
        toast.success(`Deleted ${entry.path}`);
        removeTabsUnder(entry.path);
        await loadDir(currentPath);
      } catch (e: unknown) {
        toast.error(`Delete failed: ${apiErr(e)}`);
      }
    },
    [workspace.id, currentPath, loadDir, removeTabsUnder],
  );

  const createNew = useCallback(
    async (kind: 'file' | 'folder') => {
      const name = await askText({
        title: kind === 'file' ? 'New file' : 'New folder',
        label: 'Name',
        placeholder: kind === 'file' ? 'notes.md' : 'songs',
        hint: currentPath === '.' ? undefined : `In ${currentPath}`,
        confirmLabel: 'Create',
        check: wrongName,
      });
      if (!name) return;
      const rel = currentPath === '.' ? name : `${currentPath}/${name}`;
      try {
        if (kind === 'file') {
          // 'new' is the runtime's must-not-exist sentinel: an existing file is
          // never touched, even if someone else created it a moment ago.
          await api.writeWorkspaceFile(workspace.id, rel, '', 'new');
        } else {
          const res = await api.uploadWorkspaceFiles(workspace.id, currentPath, [], [name]);
          if (res.errors.length) throw new Error(res.errors[0].error);
        }
        toast.success(`Created ${rel}`);
        await loadDir(currentPath);
        if (kind === 'file') {
          await openByPath(rel);
          if (isPhone) setMobilePane('editor');
        }
      } catch (e: unknown) {
        if (isConflict(e)) toast.error(`A file named ${rel} already exists`);
        else toast.error(`Create failed: ${apiErr(e)}`);
      }
    },
    [workspace.id, currentPath, loadDir, openByPath, isPhone],
  );

  const closeCtxMenu = useCallback(() => setCtxMenu(null), []);

  const copyPath = useCallback(
    (entry: WorkspaceFileEntry) => {
      void navigator.clipboard?.writeText(entry.path);
      toast.success(`Copied path: ${entry.path}`);
      closeCtxMenu();
    },
    [closeCtxMenu],
  );

  const downloadEntry = useCallback(
    async (entry: WorkspaceFileEntry) => {
      closeCtxMenu();
      try {
        const blob = await api.fetchWorkspaceFileRaw(workspace.id, entry.path);
        await saveBlob(blob, entry.name);
      } catch (e: unknown) {
        toast.error(`Download failed: ${apiErr(e)}`);
      }
    },
    [workspace.id, closeCtxMenu],
  );

  const renameEntry = useCallback(
    async (entry: WorkspaceFileEntry) => {
      closeCtxMenu();
      const idx = entry.path.lastIndexOf('/');
      const parent = idx >= 0 ? entry.path.slice(0, idx) : '.';
      const base = idx >= 0 ? entry.path.slice(idx + 1) : entry.path;
      const name = await askText({ title: 'Rename', label: 'New name', value: base, confirmLabel: 'Rename', check: wrongName });
      if (!name || name === base) return;
      const newPath = parent === '.' ? name : `${parent}/${name}`;
      const affected = tabsRef.current.filter((t) => t.path === entry.path || t.path.startsWith(`${entry.path}/`));
      if (affected.some((t) => t.dirty)) {
        const choice = await confirmDialog({
          title: 'Save changes before renaming?',
          body: `${entry.path} has unsaved changes. Save them first, discard them, or cancel the rename.`,
          choices: [
            { label: 'Save first', value: 'save' },
            { label: 'Discard', value: 'discard', danger: true },
          ],
        });
        if (choice === 'save') {
          // A folder rename can have several dirty children; a cancelled or
          // failed save must never be silently discarded by the move.
          for (const tab of affected.filter((t) => t.dirty && (t.kind === 'text' || t.kind === 'markdown'))) {
            if (!(await saveFile(undefined, tab.path))) return;
          }
          for (const tab of affected.filter((t) => t.dirty && isDocument(t))) {
            if (!(await saveDocumentTab(tab.path))) return;
          }
        } else if (choice === 'discard') {
          // Discarding means the move carries the saved bytes only: the dirty
          // buffer must not travel to the new path as if it were saved.
          const discarded = new Set(affected.filter((t) => t.dirty).map((t) => t.path));
          setTabs((prev) =>
            prev.map((t) => (discarded.has(t.path) ? { ...t, content: t.baseContent, dirty: false, ...(isDocument(t) ? { documentKey: (documentCount += 1) } : {}) } : t)),
          );
          affected.forEach((t) => documentEditorsRef.current.get(t.documentKey ?? 0)?.discard());
          if (active && discarded.has(active.path) && active.kind === 'markdown' && mdRichPaths[active.path]) {
            markdownEditorRef.current?.reload(active.baseContent);
          }
        } else {
          return;
        }
      }
      const rekey = (p: string) =>
        p === entry.path ? newPath : p.startsWith(`${entry.path}/`) ? newPath + p.slice(entry.path.length) : p;
      try {
        await api.moveWorkspaceFile(workspace.id, entry.path, newPath);
        toast.success(`Renamed to ${newPath}`);
        // Keep the open buffers (including children of a renamed folder), their
        // rich/source preference and their base hash: moving a file does not
        // change its bytes, so the hash still guards the next save.
        setTabs((prev) => prev.map((t) => (rekey(t.path) === t.path ? t : { ...t, path: rekey(t.path) })));
        setActiveTab((prev) => (prev ? rekey(prev) : prev));
        setMdRichPaths((prev) => Object.fromEntries(Object.entries(prev).map(([p, rich]) => [rekey(p), rich])));
        await loadDir(currentPath);
      } catch (e: unknown) {
        toast.error(`Rename failed: ${apiErr(e)}`);
      }
    },
    [active, mdRichPaths, workspace.id, currentPath, loadDir, saveFile, saveDocumentTab, closeCtxMenu],
  );

  const overwriteOriginSource = useCallback(
    async (entry: WorkspaceFileEntry) => {
      const origin = origins[entry.path];
      if (!origin) return;
      const ok = await confirmDialog({
        title: 'Overwrite source?',
        body: `Overwrite the original source at ${origin.source_path} with the current workspace copy at ${entry.path}? The source will be replaced.`,
        confirmLabel: 'Overwrite source',
        danger: true,
      });
      if (!ok) return;
      try {
        if (origin.source_kind === 'nextcloud') {
          await api.exportToNextcloud({
            workspace_id: workspace.id,
            workspace_path: entry.path,
            remote_path: origin.source_path,
            overwrite: true,
          });
        } else {
          if (entry.is_dir) {
            toast.error('Cannot overwrite a note source from a folder');
            return;
          }
          const res = await api.readWorkspaceFile(workspace.id, entry.path);
          const content = typeof res?.content === 'string' ? res.content : '';
          const title = origin.source_path.split('/').pop()?.replace(/\.md$/i, '') || 'Note';
          await api.writeNote({ title, content, path: origin.source_path, storage: 'nextcloud' });
        }
        toast.success(`Overwrote source ${origin.source_path}`);
        await refreshOrigins();
      } catch (e: unknown) {
        toast.error(`Overwrite source failed: ${apiErr(e)}`);
      }
    },
    [origins, workspace.id, refreshOrigins],
  );

  const removeOriginSource = useCallback(
    async (entry: WorkspaceFileEntry) => {
      const origin = origins[entry.path];
      if (!origin) return;
      const ok = await confirmDialog({
        title: 'Remove source?',
        body: `Remove the original source at ${origin.source_path}? The workspace copy at ${entry.path} will stay.`,
        confirmLabel: 'Remove source',
        danger: true,
      });
      if (!ok) return;
      try {
        if (origin.source_kind === 'nextcloud') {
          await api.deleteNextcloudSource({
            workspace_id: workspace.id,
            workspace_path: entry.path,
            remote_path: origin.source_path,
            confirm: true,
          });
        } else {
          const title = origin.source_path.split('/').pop()?.replace(/\.md$/i, '') || 'Note';
          await api.deleteNote(title, 'nextcloud', origin.source_path);
        }
        toast.success(`Removed source ${origin.source_path}`);
        await refreshOrigins();
      } catch (e: unknown) {
        toast.error(`Remove source failed: ${apiErr(e)}`);
      }
    },
    [origins, workspace.id, refreshOrigins],
  );

  // Upload any number of files and whole folder trees (recursively, empty
  // folders included when dropped) into the folder being viewed.
  const runUpload = useCallback(
    async (sel: UploadSelection) => {
      if (sel.items.length === 0 && sel.dirs.length === 0) {
        if (sel.ignored) toast.error(`Nothing to upload: ${sel.ignored} file(s) inside .git are never uploaded`);
        return;
      }
      const target = currentPath;
      setUploadProgress({ sent: 0, total: sel.items.reduce((n, i) => n + i.file.size, 0) });
      try {
        const out = await uploadSelection(
          sel,
          (batch, onBytes) =>
            api.uploadWorkspaceFiles(workspace.id, target, batch.items, batch.dirs, { onUploadBytes: onBytes }),
          (sent, total) => setUploadProgress({ sent, total }),
        );
        const parts = [`${out.uploaded} file(s)`];
        if (out.createdDirs) parts.push(`${out.createdDirs} folder(s)`);
        if (out.skipped) parts.push(`${out.skipped} skipped`);
        if (sel.ignored) parts.push(`${sel.ignored} .git file(s) left out`);
        if (out.errors.length) {
          toast.error(`Uploaded ${parts.join(', ')}; ${out.errors.length} failed: ${out.errors[0].relative_path}: ${out.errors[0].error}`);
          setToolOutput(out.errors.map((e) => `${e.relative_path}: ${e.error}`).join('\n'));
        } else {
          toast.success(`Uploaded ${parts.join(', ')}`);
        }
      } catch (err: unknown) {
        toast.error(`Upload failed: ${apiErr(err)}`);
      } finally {
        setUploadProgress(null);
        await loadDir(target);
      }
    },
    [workspace.id, currentPath, loadDir],
  );

  const onUpload = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = e.target.files ? Array.from(e.target.files) : [];
      e.target.value = '';
      if (files.length) void runUpload(selectionFromFileList(files));
    },
    [runUpload],
  );

  const dropHandlers = useMemo(
    () => ({
      onDragEnter: (e: React.DragEvent) => {
        if (!Array.from(e.dataTransfer.types).includes('Files')) return;
        e.preventDefault();
        dragDepth.current += 1;
        setDropActive(true);
      },
      onDragOver: (e: React.DragEvent) => {
        if (!Array.from(e.dataTransfer.types).includes('Files')) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
      },
      onDragLeave: () => {
        dragDepth.current = Math.max(0, dragDepth.current - 1);
        if (dragDepth.current === 0) setDropActive(false);
      },
      onDrop: (e: React.DragEvent) => {
        if (!Array.from(e.dataTransfer.types).includes('Files')) return;
        e.preventDefault();
        dragDepth.current = 0;
        setDropActive(false);
        // Must start reading the DataTransfer before this handler returns.
        void selectionFromDataTransfer(e.dataTransfer).then(runUpload, (err: unknown) =>
          toast.error(`Could not read the dropped items: ${apiErr(err)}`),
        );
      },
    }),
    [runUpload],
  );

  const gitDiffView = useCallback(async () => {
    setGitBusy(true);
    try {
      const res = await api.workspaceGitDiff(workspace.id);
      setDiffText(res?.diff ?? '');
      setShowDiff(true);
    } catch (e: unknown) {
      toast.error(`Git diff failed: ${apiErr(e)}`);
    } finally {
      setGitBusy(false);
    }
  }, [workspace.id]);

  const gitCommit = useCallback(async () => {
    if (!commitMsg.trim()) {
      toast.error('Enter a commit message');
      return;
    }
    setGitBusy(true);
    try {
      await api.workspaceGitAdd(workspace.id, []);
      const res = await api.workspaceGitCommit(workspace.id, commitMsg.trim());
      toast.success(`Committed: ${res?.message ?? ''}`);
      setCommitMsg('');
      await refreshGit();
    } catch (e: unknown) {
      toast.error(`Commit failed: ${apiErr(e)}`);
    } finally {
      setGitBusy(false);
    }
  }, [workspace.id, commitMsg, refreshGit]);

  const gitPush = useCallback(async () => {
    setGitBusy(true);
    try {
      const res = await api.workspaceGitPush(workspace.id);
      toast.success(res?.message ?? 'Pushed');
      await refreshGit();
    } catch (e: unknown) {
      toast.error(`Push failed: ${apiErr(e)}`);
    } finally {
      setGitBusy(false);
    }
  }, [workspace.id, refreshGit]);

  const gitFetch = useCallback(async () => {
    setGitBusy(true);
    try {
      const res = await api.workspaceGitFetch(workspace.id);
      toast.success(res?.message ?? 'Fetched');
      await refreshGit();
    } catch (e: unknown) {
      toast.error(`Fetch failed: ${apiErr(e)}`);
    } finally {
      setGitBusy(false);
    }
  }, [workspace.id, refreshGit]);

  const runLint = useCallback(async () => {
    setToolBusy(true);
    setToolOutput('Running lint...');
    try {
      const res = await api.workspaceLint({ workspace_id: workspace.id, path: activeTab ?? undefined });
      setToolOutput(res?.output ?? JSON.stringify(res));
    } catch (e: unknown) {
      setToolOutput(`Lint failed: ${apiErr(e)}`);
    } finally {
      setToolBusy(false);
    }
  }, [workspace.id, activeTab]);

  const syncNextcloud = useCallback(
    async (direction?: WorkspaceSyncDirection) => {
      if (!workspace.nextcloud_path) {
        toast.error('This workspace has no Nextcloud folder configured');
        return;
      }
      setToolBusy(true);
      setToolOutput(`Syncing with Nextcloud ${workspace.nextcloud_path}...`);
      try {
        const { result } = await api.syncWorkspace(workspace.id, direction ? { direction } : {});
        const lines = [
          `Direction: ${result.direction}  <->  ${result.remote_root}`,
          `Uploaded ${result.uploaded.length}, downloaded ${result.downloaded.length}, ` +
            `deleted here ${result.deleted_local.length}, deleted in Nextcloud ${result.deleted_remote.length}`,
          ...result.conflicts.map((c) => `CONFLICT ${c.path}: Nextcloud version saved as ${c.remote_copy}`),
          ...result.errors.map((e) => `ERROR ${e.path}: ${e.error}`),
        ];
        setToolOutput(lines.join('\n'));
        const status = result.errors.length ? 'error' : result.conflicts.length ? 'conflicts' : 'ok';
        setSyncInfo({ at: new Date().toISOString(), status, error: result.errors[0]?.error ?? null });
        if (result.errors.length) toast.error(`Sync finished with ${result.errors.length} error(s)`);
        else if (result.conflicts.length) toast(`Sync finished: ${result.conflicts.length} conflict(s) kept as copies`);
        else toast.success(result.changed ? 'Nextcloud sync complete' : 'Already in sync');
        if (result.changed) await loadDir(currentPath);
      } catch (e: unknown) {
        const msg = apiErr(e);
        setSyncInfo({ at: new Date().toISOString(), status: 'error', error: msg });
        setToolOutput(`Sync failed: ${msg}`);
        toast.error(`Sync failed: ${msg}`);
      } finally {
        setToolBusy(false);
      }
    },
    [workspace.id, workspace.nextcloud_path, currentPath, loadDir],
  );

  const loadMissions = useCallback(async () => {
    setMissionsLoading(true);
    try {
      const list = await api.getWorkspaceMissions(workspace.id, 25);
      setMissions(Array.isArray(list) ? list : []);
    } catch (e: unknown) {
      toast.error(`Failed to load missions: ${apiErr(e)}`);
    } finally {
      setMissionsLoading(false);
    }
  }, [workspace.id]);

  useEffect(() => {
    if (activeView === 'chat') {
      void (async () => {
        await loadMissions();
      })();
    }
  }, [activeView, loadMissions]);

  const loadChats = useCallback(async () => {
    setChatsLoading(true);
    try {
      setChats(await api.listWorkspaceChats(workspace.id));
    } catch (e: unknown) {
      toast.error(`Failed to load chats: ${apiErr(e)}`);
    } finally {
      setChatsLoading(false);
    }
  }, [workspace.id]);

  useEffect(() => {
    if (activeView === 'chat') {
      void (async () => {
        await loadChats();
      })();
    }
  }, [activeView, loadChats]);

  /** Open or focus a Workspace Chat tab in clean OpenWebUI / Antigravity Chat Focus mode. */
  const focusChatView = useCallback(async () => {
    setLayoutMode('chat');
    setTabletDrawerOpen(false);
    setShowDiff(false);
    const existing = tabs.find((t) => t.kind === 'chat');
    if (existing) {
      setActiveTab(existing.path);
      setMobilePane('editor');
      return;
    }
    try {
      const created = await api.createWorkspaceChat(workspace.id);
      openChatTab(created.id, created.title || 'New Chat');
      setMobilePane('editor');
      void loadChats();
    } catch (e: unknown) {
      toast.error(`Could not open chat: ${apiErr(e)}`);
    }
  }, [tabs, workspace.id, openChatTab, loadChats]);

  /** Start a chat from the sidebar: it opens as a tab and sends its first message there. */
  const startChat = useCallback(
    async (message: string, mode: WorkspaceAskMode) => {
      try {
        const chat = await api.createWorkspaceChat(workspace.id);
        setPendingChatMessages((prev) => ({ ...prev, [chat.id]: { message, mode } }));
        openChatTab(chat.id, message.slice(0, 60));
        void haptics.trigger('light');
        void loadChats();
      } catch (e: unknown) {
        toast.error(`Could not start a chat: ${apiErr(e)}`);
      }
    },
    [workspace.id, openChatTab, haptics, loadChats],
  );

  const deleteChat = useCallback(
    async (chatId: string) => {
      try {
        await api.deleteWorkspaceChat(workspace.id, chatId);
        setTabs((prev) => prev.filter((t) => t.path !== `chat:${chatId}`));
        setChats((prev) => prev.filter((c) => c.id !== chatId));
      } catch (e: unknown) {
        toast.error(`Could not delete the chat: ${apiErr(e)}`);
      }
    },
    [workspace.id],
  );

  const setChatTitle = useCallback((chatId: string, title: string) => {
    setTabs((prev) => prev.map((t) => (t.path === `chat:${chatId}` && t.content !== title ? { ...t, content: title } : t)));
    setChats((prev) => prev.map((c) => (c.id === chatId ? { ...c, title } : c)));
  }, []);

  const setChatRunning = useCallback((chatId: string, running: boolean) => {
    setRunningChats((prev) => {
      if (prev.has(chatId) === running) return prev;
      const next = new Set(prev);
      if (running) next.add(chatId);
      else next.delete(chatId);
      return next;
    });
  }, []);

  const testEsphomeConfig = useCallback(async (filePath?: string) => {
    const targetPath = filePath || active?.path;
    if (!targetPath) return;
    setProblems({ open: true, text: `Validating ESPHome config in ${targetPath}...`, count: 0 });
    try {
      const res = await api.validateWorkspaceEsphome(workspace.id, targetPath);
      const text = (res as { output?: string })?.output ?? res?.message ?? JSON.stringify(res);
      const count = (text.match(/error|warning|issue|❌|⚠️/gi) ?? []).length;
      setProblems({ open: true, text, count });
      if (res?.status === 'SUCCESS' && count === 0) {
        toast.success('ESPHome configuration is valid!');
      } else if (res?.status === 'FAILURE') {
        toast.error(res.message || 'ESPHome configuration errors found');
      }
    } catch (e: unknown) {
      setProblems({ open: true, text: `Validation failed: ${apiErr(e)}`, count: 1 });
      toast.error(`Validation failed: ${apiErr(e)}`);
    }
  }, [active, workspace.id]);

  const askJarvisEsphome = useCallback((filePath?: string) => {
    const targetPath = filePath || active?.path || 'ESPHome configuration';
    const prompt = `Help me edit and improve the ESPHome configuration in "${targetPath}". Please check the components, wifi settings, pins, and sensors.`;
    void startChat(prompt, 'auto');
  }, [active, startChat]);

  const runFlashEsphome = useCallback(async () => {
    if (!flashDevice.trim()) {
      toast.error('Select a target ESPHome device');
      return;
    }
    if (!flashPath.trim()) {
      toast.error('Specify a firmware binary path (.bin)');
      return;
    }
    setFlashing(true);
    try {
      const res = await api.flashWorkspaceEsphome(workspace.id, {
        device: flashDevice.trim(),
        path: flashPath.trim(),
        password: flashPassword.trim() || undefined,
      });
      toast.success(res.message || `Flashed ${res.filename} to ${flashDevice}`);
      setShowFlashModal(false);
    } catch (e: unknown) {
      toast.error(apiErr(e) || 'Failed to flash device');
    } finally {
      setFlashing(false);
    }
  }, [flashDevice, flashPath, flashPassword, workspace.id, setShowFlashModal]);

  const refineLastMission = useCallback(async () => {
    const last = missions[0];
    if (!last) {
      toast.error('No missions to refine');
      return;
    }
    if (!refineInput.trim()) {
      toast.error('Enter a refinement directive');
      return;
    }
    setRefineBusy(true);
    try {
      const res = await api.refineRavenMission(last.id, refineInput.trim());
      toast.success(`Refining mission #${res.mission_id}`);
      setRefineInput('');
      await loadMissions();
    } catch (e: unknown) {
      toast.error(`Refine failed: ${apiErr(e)}`);
    } finally {
      setRefineBusy(false);
    }
  }, [missions, refineInput, loadMissions]);

  // Donor candidates for a face swap: images in the current folder other than
  // the one being edited. A swap needs two different photos, so the open image
  // is excluded here as well as in the action's own guard.
  const donorImages = useMemo(
    () => entries.filter((e) => !e.is_dir && isImagePath(e.path) && e.path !== active?.path),
    [entries, active?.path, isImagePath],
  );

  const runImageTask = useCallback(
    async (mode: 'txt2img' | 'img2img' | 'upscale') => {
      if (mode !== 'txt2img' && !active) {
        toast.error('Select a source image first');
        return;
      }
      if (!sdPrompt.trim() && mode !== 'upscale') {
        toast.error('Enter a prompt');
        return;
      }
      setSdBusy(true);
      try {
        if (mode === 'txt2img') {
          const res = await api.generateImage({ prompt: sdPrompt.trim(), model: sdModel || undefined });
          const b64 = res?.data?.[0]?.b64_json ?? null;
          if (!b64) {
            toast.error('Stable Diffusion returned no image');
            return;
          }
          const fname = `${mode}_${Date.now()}.png`;
          const rel = baseDirOf(currentPath) + fname;
          await api.writeWorkspaceFileBase64(workspace.id, rel, b64);
          toast.success(`Saved ${rel}`);
          await loadDir(currentPath);
          await openByPath(rel);
          return;
        }
        const prompt =
          mode === 'upscale'
            ? sdPrompt.trim() || 'upscale to 2x higher resolution, enhance fine details'
            : sdPrompt.trim();
        const fname = `${mode}_${Date.now()}.png`;
        const rel = baseDirOf(currentPath) + fname;
        const res = await api.workspaceEditImage(workspace.id, {
          prompt,
          image_path: active!.path,
          output_path: rel,
          model: sdModel || undefined,
          size: sdSize || undefined,
        });
        if (res?.status !== 'SUCCESS') {
          toast.error(res?.message || 'Image edit failed');
          return;
        }
        const saved = res?.detail?.output_path || rel;
        toast.success(`Saved ${saved}`);
        await loadDir(currentPath);
        await openByPath(saved);
      } catch (e: unknown) {
        toast.error(`SD task failed: ${apiErr(e)}`);
      } finally {
        setSdBusy(false);
      }
    },
    [active, sdPrompt, sdModel, sdSize, currentPath, workspace.id, loadDir, openByPath, baseDirOf],
  );

  const runRestyle = useCallback(
    async (presetPrompt: string) => {
      if (!active) {
        toast.error('Select a source image first');
        return;
      }
      setSdBusy(true);
      try {
        const fname = `restyle_${Date.now()}.png`;
        const rel = baseDirOf(currentPath) + fname;
        const res = await api.workspaceEditImage(workspace.id, {
          prompt: presetPrompt,
          image_path: active.path,
          output_path: rel,
          model: sdModel || undefined,
          size: sdSize || undefined,
        });
        if (res?.status !== 'SUCCESS') {
          toast.error(res?.message || 'Restyle failed');
          return;
        }
        const saved = res?.detail?.output_path || rel;
        toast.success(`Saved ${saved}`);
        await loadDir(currentPath);
        await openByPath(saved);
      } catch (e: unknown) {
        toast.error(`Restyle failed: ${apiErr(e)}`);
      } finally {
        setSdBusy(false);
      }
    },
    [active, sdModel, sdSize, currentPath, workspace.id, loadDir, openByPath, baseDirOf],
  );

  // A face swap needs two images: the open one is the photo to keep, faceDonor
  // is the photo the face is copied from. The server rejects a swap with no
  // donor rather than quietly editing the wrong photo, so the action is gated
  // here too and the reason is shown instead of a silent no-op.
  const runFaceSwap = useCallback(async () => {
    if (!active) {
      toast.error('Open the photo you want to keep first');
      return;
    }
    if (!faceDonor) {
      toast.error('Choose the donor photo to copy the face from');
      return;
    }
    if (faceDonor === active.path) {
      toast.error('The donor must be a different photo than the one you are editing');
      return;
    }
    setSdBusy(true);
    try {
      const fname = `faceswap_${Date.now()}.png`;
      const rel = baseDirOf(currentPath) + fname;
      const res = await api.workspaceEditImage(workspace.id, {
        prompt:
          sdPrompt.trim() ||
          'Copy the face from the donor photo onto the person in this photo, matching skin tone and lighting, and keep this photo\'s background, pose, clothing and framing.',
        image_path: active.path,
        face_image_path: faceDonor,
        output_path: rel,
        model: sdModel || undefined,
        size: sdSize || undefined,
      });
      if (res?.status !== 'SUCCESS') {
        toast.error(res?.message || 'Face swap failed');
        return;
      }
      const saved = res?.detail?.output_path || rel;
      toast.success(`Face swapped onto ${saved}`);
      await loadDir(currentPath);
      await openByPath(saved);
    } catch (e: unknown) {
      toast.error(`Face swap failed: ${apiErr(e)}`);
    } finally {
      setSdBusy(false);
    }
  }, [active, faceDonor, sdPrompt, sdModel, sdSize, currentPath, workspace.id, loadDir, openByPath, baseDirOf]);

  // New picture, same people. Unlike a swap this needs no second image, so it
  // works on the single-image path the backend actually supports today.
  const runFacePreserve = useCallback(async () => {
    if (!active) {
      toast.error('Open the photo whose faces you want to keep first');
      return;
    }
    const scene = faceKeepScene.trim();
    if (!scene && !hasIdentityInstruction(sdPrompt)) {
      toast.error('Describe the new scene you want');
      return;
    }
    setSdBusy(true);
    try {
      // If the user already wrote their own identity instruction in the shared
      // prompt box, use theirs alone; stacking two identity blocks makes the
      // model over-weight the face and ignore the new scene.
      const prompt = scene
        ? hasIdentityInstruction(sdPrompt)
          ? `${scene}\n\n${sdPrompt.trim()}`
          : buildFacePreservePrompt(scene, faceKeepCount)
        : sdPrompt.trim();
      const fname = `facekeep_${Date.now()}.png`;
      const rel = baseDirOf(currentPath) + fname;
      const res = await api.workspaceEditImage(workspace.id, {
        prompt,
        image_path: active.path,
        output_path: rel,
        model: sdModel || undefined,
        size: sdSize || undefined,
      });
      if (res?.status !== 'SUCCESS') {
        toast.error(res?.message || 'Face-preserving generate failed');
        return;
      }
      const saved = res?.detail?.output_path || rel;
      toast.success(`New image saved: ${saved}`);
      await loadDir(currentPath);
      await openByPath(saved);
    } catch (e: unknown) {
      toast.error(`Face-preserving generate failed: ${apiErr(e)}`);
    } finally {
      setSdBusy(false);
    }
  }, [active, faceKeepScene, faceKeepCount, sdPrompt, sdModel, sdSize, currentPath, workspace.id, loadDir, openByPath, baseDirOf]);

  const runOcr = useCallback(async () => {
    if (!active) {
      toast.error('Select an image first');
      return;
    }
    setOcrBusy(true);
    setOcrResult(null);
    try {
      const res = await api.workspaceOcr(workspace.id, { image_path: active.path });
      if (res?.status === 'SUCCESS' || res?.status === 'PARTIAL') {
        setOcrResult(res.detail ?? {});
        toast.success(res?.message || 'OCR complete');
      } else {
        toast.error(res?.message || 'OCR failed');
      }
    } catch (e: unknown) {
      toast.error(`OCR failed: ${apiErr(e)}`);
    } finally {
      setOcrBusy(false);
    }
  }, [active, workspace.id]);

  const breadcrumbs = useMemo(() => {
    if (currentPath === '.') return ['~'];
    return ['~', ...currentPath.split('/')];
  }, [currentPath]);

  const statusMission = missions[0];

  const sheetItemClass = 'min-h-12 rounded-lg text-sm';
  const longName = workspace.display_name.length > 14;

  /** One row's actions, shared by the desktop context menu and the phone sheet. */
  const renderEntryActions = (entry: WorkspaceFileEntry, close: () => void, phone = false) => {
    const origin = origins[entry.path];
    return (
      <>
        <FileCtxMenuItem
          icon={entry.is_dir ? <Folder size={14} /> : <FileIcon size={14} />}
          label="Open"
          className={phone ? sheetItemClass : undefined}
          onClick={() => {
            close();
            void openFile(entry);
          }}
        />
        {!entry.is_dir && (
          <FileCtxMenuItem
            icon={<Download size={14} />}
            label="Download"
            className={phone ? sheetItemClass : undefined}
            onClick={() => {
              close();
              void downloadEntry(entry);
            }}
          />
        )}
        <FileCtxMenuItem
          icon={<Copy size={14} />}
          label="Copy path"
          className={phone ? sheetItemClass : undefined}
          onClick={() => {
            close();
            copyPath(entry);
          }}
        />
        <FileCtxMenuItem
          icon={<Pencil size={14} />}
          label="Rename"
          className={phone ? sheetItemClass : undefined}
          onClick={() => {
            close();
            void renameEntry(entry);
          }}
        />
        <FileCtxMenuItem
          icon={<CloudUpload size={14} />}
          label="Send to Nextcloud"
          className={phone ? sheetItemClass : undefined}
          onClick={() => {
            close();
            setSendToNextcloudPath(entry.path);
          }}
        />
        {origin && (
          <>
            <div className="my-1 h-px bg-white/10" />
            <div className="px-3 py-1 text-xs uppercase tracking-wide text-slate-500">
              {origin.source_kind === 'nextcloud' ? 'Copied from Nextcloud' : 'Copied from Notes'}
            </div>
            <FileCtxMenuItem
              icon={<CloudUpload size={14} />}
              label="Overwrite source"
              className={phone ? sheetItemClass : undefined}
              onClick={() => {
                close();
                void overwriteOriginSource(entry);
              }}
            />
            <FileCtxMenuItem
              icon={<Trash2 size={14} />}
              label="Remove source"
              danger
              className={phone ? sheetItemClass : undefined}
              onClick={() => {
                close();
                void removeOriginSource(entry);
              }}
            />
          </>
        )}
        <div className="my-1 h-px bg-white/10" />
        <FileCtxMenuItem
          icon={<Trash2 size={14} />}
          label="Delete"
          danger
          className={phone ? sheetItemClass : undefined}
          onClick={() => {
            close();
            void deleteEntry(entry);
          }}
        />
      </>
    );
  };

  /** The folder's actions, behind the phone's single "+" button. */
  const renderFolderActions = (close: () => void, phone = false) => (
    <>
      <FileCtxMenuItem
        icon={<FilePlus size={14} />}
        label="New file here"
        className={phone ? sheetItemClass : undefined}
        onClick={() => {
          close();
          void createNew('file');
        }}
      />
      <FileCtxMenuItem
        icon={<FolderPlus size={14} />}
        label="New folder here"
        className={phone ? sheetItemClass : undefined}
        onClick={() => {
          close();
          void createNew('folder');
        }}
      />
      <FileCtxMenuItem
        icon={<Upload size={14} />}
        label="Upload files here"
        className={phone ? sheetItemClass : undefined}
        onClick={() => {
          close();
          fileInputRef.current?.click();
        }}
      />
      {canPickFolders && (
        <FileCtxMenuItem
          icon={<FolderUp size={14} />}
          label="Upload folder here"
          className={phone ? sheetItemClass : undefined}
          onClick={() => {
            close();
            folderInputRef.current?.click();
          }}
        />
      )}
      <div className="my-1 h-px bg-white/10" />
      <FileCtxMenuItem
        icon={<Download size={14} />}
        label="Pull notes"
        className={phone ? sheetItemClass : undefined}
        onClick={() => {
          close();
          setPullNotesOpen(true);
        }}
      />
      <FileCtxMenuItem
        icon={<CloudDownload size={14} />}
        label="Import from Nextcloud"
        className={phone ? sheetItemClass : undefined}
        onClick={() => {
          close();
          setImportNextcloudOpen(true);
        }}
      />
      <div className="my-1 h-px bg-white/10" />
      <FileCtxMenuItem
        icon={<RefreshCw size={14} />}
        label="Refresh"
        className={phone ? sheetItemClass : undefined}
        onClick={() => {
          close();
          void loadDir(currentPath);
        }}
      />
    </>
  );

  /** The open file's secondary actions, so the phone header is Save + "⋯". */
  const renderEditorActions = (close: () => void, phone = false) => {
    if (!active) return null;
    const activeOrigin = active.kind !== 'chat' ? origins[active.path] : undefined;
    const activeEntry = active.kind !== 'chat'
      ? ({ path: active.path, name: active.path.split('/').pop() || active.path, is_dir: false } as WorkspaceFileEntry)
      : null;
    return (
      <>
        {activeEntry && (
          <>
            <FileCtxMenuItem
              icon={<CloudUpload size={14} />}
              label="Send to Nextcloud"
              className={phone ? sheetItemClass : undefined}
              onClick={() => {
                close();
                setSendToNextcloudPath(activeEntry.path);
              }}
            />
            {activeOrigin && (
              <>
                <div className="px-3 py-1 text-xs uppercase tracking-wide text-slate-500">
                  {activeOrigin.source_kind === 'nextcloud' ? 'Copied from Nextcloud' : 'Copied from Notes'}
                </div>
                <FileCtxMenuItem
                  icon={<CloudUpload size={14} />}
                  label="Overwrite source"
                  className={phone ? sheetItemClass : undefined}
                  onClick={() => {
                    close();
                    void overwriteOriginSource(activeEntry);
                  }}
                />
                <FileCtxMenuItem
                  icon={<Trash2 size={14} />}
                  label="Remove source"
                  danger
                  className={phone ? sheetItemClass : undefined}
                  onClick={() => {
                    close();
                    void removeOriginSource(activeEntry);
                  }}
                />
              </>
            )}
            <div className="my-1 h-px bg-white/10" />
          </>
        )}
        {active.kind === 'xlsx' && active.path.toLowerCase().endsWith('.csv') && (
          <FileCtxMenuItem
            icon={<FileText size={14} />}
            label="Edit as text"
            className={phone ? sheetItemClass : undefined}
            onClick={() => {
              close();
              void editTableAsText(active.path);
            }}
          />
        )}
        {active.kind === 'text' && (
          <>
            <FileCtxMenuItem
              icon={<Code2 size={14} />}
              label={vimMode ? 'Turn off Vim keys' : 'Turn on Vim keys'}
              className={phone ? sheetItemClass : undefined}
              onClick={() => {
                close();
                setVimMode((v) => !v);
              }}
            />
            <FileCtxMenuItem
              icon={<CheckCircle2 size={14} />}
              label="Validate / lint"
              className={phone ? sheetItemClass : undefined}
              onClick={() => {
                close();
                validateFile();
              }}
            />
            {(active.path.endsWith('.yaml') || active.path.endsWith('.yml')) && (
              <>
                <FileCtxMenuItem
                  icon={<CheckCircle2 size={14} />}
                  label="Test ESPHome config"
                  className={phone ? sheetItemClass : undefined}
                  onClick={() => {
                    close();
                    void testEsphomeConfig();
                  }}
                />
                <FileCtxMenuItem
                  icon={<MessageSquare size={14} />}
                  label="Ask Jarvis"
                  className={phone ? sheetItemClass : undefined}
                  onClick={() => {
                    close();
                    askJarvisEsphome();
                  }}
                />
              </>
            )}
            {isAdmin && (
              <FileCtxMenuItem
                icon={<Zap size={14} />}
                label="Flash device"
                className={phone ? sheetItemClass : undefined}
                onClick={() => {
                  close();
                  if (active.path.endsWith('.bin')) setFlashPath(active.path);
                  setShowFlashModal(true);
                }}
              />
            )}
            {gitEnabled && (
              <FileCtxMenuItem
                icon={<GitPullRequest size={14} />}
                label="View diff"
                className={phone ? sheetItemClass : undefined}
                onClick={() => {
                  close();
                  gitDiffView();
                }}
              />
            )}
          </>
        )}
        {active.kind === 'markdown' && (
          <FileCtxMenuItem
            icon={<FileText size={14} />}
            label={mdRichPaths[active.path] ? 'Switch to source view' : 'Switch to rich editor'}
            className={phone ? sheetItemClass : undefined}
            disabled={!!richBlockReason}
            title={richBlockReason}
            onClick={() => {
              close();
              void toggleMarkdownRich();
            }}
          />
        )}
        {active.kind !== 'chat' && (
          <FileCtxMenuItem
            icon={<Download size={14} />}
            label="Download"
            className={phone ? sheetItemClass : undefined}
            onClick={() => {
              close();
              if (active.kind === 'image') downloadImage();
              else if (active.kind === 'audio' || active.kind === 'video' || active.kind === 'pdf' || active.kind === 'docx' || active.kind === 'xlsx' || active.kind === 'odf' || active.kind === 'other') {
                if (active.blobUrl) downloadBlobUrl(active.blobUrl, active.path);
              } else {
                downloadFile();
              }
            }}
          />
        )}
      </>
    );
  };

  const canSaveActive =
    (active?.kind === 'text' || active?.kind === 'markdown' || active?.kind === 'docx' || active?.kind === 'odf') &&
    !active.truncated;
  const openPanel = (view: 'tools' | 'integrations' | 'git') => {
    setLayoutMode('ide');
    setActiveView(view);
    setMobilePane('panel');
  };
  /** The one thing this mode is for. */
  const openMain = () => {
    if (mode.id === 'music') setMusicOpen(true);
    else if (mode.id === 'writing') void createNew('file');
    else {
      openPanel('tools');
      if (isTablet) setTabletDrawerOpen(true);
    }
  };
  const saveActive = async () => {
    if (!active) return;
    if (isDocument(active)) return void saveDocumentTab();
    // The rich editor hands its words over after a short pause; Save does not wait for that.
    const rich = active.kind === 'markdown' && mdRichPaths[active.path] ? await markdownEditorRef.current?.flush() : undefined;
    void saveFile(typeof rich === 'string' ? rich : undefined);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex flex-col bg-[#0a0e1a] text-slate-200 safe-area-top safe-area-bottom"
      data-testid="workspace-ide"
      data-mobile-pane={mobilePane}
      data-active-view={activeView}
    >
      {/* Title bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 border-b border-white/10 bg-[#0d1222]">
        {/* On a phone a long name gets a line of its own under the buttons. */}
        <div className={cn('flex md:flex-wrap items-center gap-2 min-w-0 flex-1', longName && 'max-md:contents')}>
          <button
            type="button"
            onClick={() => setPickingMode(true)}
            aria-label={`Mode: ${mode.label}. Change it`}
            title="What this workspace is for"
            className="flex min-h-9 shrink-0 items-center gap-1.5 rounded-lg border border-indigo-400/30 bg-indigo-500/15 px-2 text-xs font-semibold text-indigo-200 transition-colors hover:bg-indigo-500/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 pointer-coarse:min-h-11 pointer-coarse:min-w-11 max-md:justify-center"
          >
            <mode.icon size={16} className="shrink-0" />
            <span className="max-md:hidden">{mode.label}</span>
            <ChevronDown size={14} className="shrink-0 opacity-70 max-md:hidden" />
          </button>
          <span className={cn('font-semibold text-white text-sm leading-tight break-words min-w-0 max-w-full', longName && 'max-md:order-last max-md:basis-full')}>{workspace.display_name}</span>
          <button
            type="button"
            onClick={() => setShowSecrets(true)}
            data-testid="ws-privacy-pill"
            title={
              workspacePrivacy === 'dev'
                ? 'Dev workspace: Alpaca Curator enabled via Zero-Secret Auth-Broker'
                : 'Private workspace: 100% local models only'
            }
            className={cn(
              'hidden sm:inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-bold uppercase tracking-wider transition-colors',
              workspacePrivacy === 'dev'
                ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25'
                : 'border-amber-500/35 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20',
            )}
          >
            {workspacePrivacy === 'dev' ? 'Dev / Curator' : 'Private / Local'}
          </button>
          {selectedModel && (
            <button
              type="button"
              onClick={() => {
                setLayoutMode('ide');
                setActiveView('integrations');
                if (isTablet) setTabletDrawerOpen(true);
                if (isPhone) setMobilePane('panel');
              }}
              title={`Active Alpaca model override: ${selectedModel}`}
              data-testid="ws-active-model-pill"
              className="hidden md:inline-flex shrink-0 items-center gap-1 rounded-full border border-indigo-400/35 bg-indigo-500/15 px-2 py-0.5 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25 max-w-[160px]"
            >
              <Cpu size={10} className="shrink-0" />
              <span className="break-all">{selectedModel}</span>
            </button>
          )}
          <span className="text-xs text-slate-500 break-all hidden xl:inline">
            {workspace.resolved_path ?? workspace.local_path}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 shrink-0 max-w-full">
          {/* OpenWebUI / Antigravity layout toggle: Chat Focus vs IDE Split */}
          <div
            role="group"
            aria-label="Workspace layout"
            data-testid="ws-layout-toggle"
            className="inline-flex items-center rounded-lg border border-white/10 bg-black/40 p-0.5"
          >
            <button
              type="button"
              onClick={() => void focusChatView()}
              aria-pressed={layoutMode === 'chat'}
              data-testid="ws-layout-chat"
              className={cn(
                'inline-flex min-h-8 pointer-coarse:min-h-10 items-center gap-1 rounded-md px-2.5 text-xs font-medium transition-colors',
                layoutMode === 'chat'
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-400 hover:text-white',
              )}
            >
              <MessageSquare size={13} />
              <span className="max-md:sr-only">Chat</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setLayoutMode('ide');
                if (isPhone) setMobilePane('panel');
              }}
              aria-pressed={layoutMode === 'ide'}
              data-testid="ws-layout-ide"
              className={cn(
                'inline-flex min-h-8 pointer-coarse:min-h-10 items-center gap-1 rounded-md px-2.5 text-xs font-medium transition-colors',
                layoutMode === 'ide'
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-400 hover:text-white',
              )}
            >
              <Code2 size={13} />
              <span className="max-md:sr-only">IDE</span>
            </button>
          </div>
          {/* On a phone the bottom bar has the main places; the rest sits behind
              one button, so the name of the workspace has room. */}
          <button
            type="button"
            onClick={() => setPhoneSheet('workspace')}
            className="md:hidden flex min-h-11 min-w-11 items-center justify-center rounded-lg text-slate-300 hover:text-white hover:bg-white/10"
            aria-label="More in this workspace"
          >
            <MoreHorizontal size={20} />
          </button>
          <button
            onClick={() => setShowSecrets(true)}
            className="hidden md:flex items-center justify-center p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 text-slate-400 hover:text-white hover:bg-white/10 rounded-lg transition-all"
            aria-label="Secrets & Environment"
            title="Secrets, Privacy & Curator Broker"
          >
            <KeyRound size={16} />
          </button>
          <button
            onClick={onClose}
            className="flex items-center justify-center p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 text-slate-400 hover:text-white hover:bg-white/10 rounded-lg transition-all"
            aria-label="Close"
          >
            <X size={18} />
          </button>
        </div>
      </div>

      <div className="relative flex-1 min-h-0 flex">
        {/* Activity Bar */}
        {showSecrets && (
          <WorkspaceSecrets
            workspace={{ ...workspace, privacy: workspacePrivacy }}
            onClose={() => setShowSecrets(false)}
            onUpdated={(u) => {
              if (u.privacy) {
                setPrivacyOverride({
                  workspaceId: workspace.id,
                  sourcePrivacy: workspacePropPrivacy,
                  privacy: u.privacy,
                });
              }
              void loadIntegrations();
            }}
          />
        )}
        <div className="hidden md:flex w-12 shrink-0 bg-[#0b0f1a] border-r border-white/10 flex-col items-center py-2 gap-1 z-30">
          {mode.main ? (
            <button
              type="button"
              title={mode.main.label}
              aria-label={mode.main.label}
              onClick={openMain}
              className="mb-1 flex h-10 w-10 items-center justify-center rounded-lg bg-indigo-600 text-white transition-colors hover:bg-indigo-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-300 pointer-coarse:min-h-11 pointer-coarse:min-w-11"
            >
              <mode.main.icon size={20} />
            </button>
          ) : null}
          {ACTIVITY.map((a) => {
            const Icon = a.icon;
            const isActive =
              a.id === 'terminal' && terminalPosition === 'bottom'
                ? terminalOpen
                : activeView === a.id && (isTablet ? tabletDrawerOpen : layoutMode === 'ide');
            return (
              <button
                key={a.id}
                title={a.label}
                onClick={() => {
                  if (a.id === 'terminal') {
                    if (terminalPosition === 'bottom') {
                      setTerminalOpen((prev) => !prev);
                    } else {
                      setActiveView('terminal');
                      if (isTablet) setTabletDrawerOpen(true);
                    }
                  } else if (isTablet) {
                    if (activeView === a.id && tabletDrawerOpen) {
                      setTabletDrawerOpen(false);
                    } else {
                      setActiveView(a.id);
                      setTabletDrawerOpen(true);
                    }
                  } else {
                    if (layoutMode === 'chat') setLayoutMode('ide');
                    setActiveView(a.id);
                    setMobilePane('panel');
                  }
                }}
                className={cn(
                  'relative w-10 h-10 pointer-coarse:min-h-11 pointer-coarse:min-w-11 flex items-center justify-center rounded-lg transition-colors',
                  isActive ? 'text-white bg-white/10' : 'text-slate-500 hover:text-slate-200',
                )}
              >
                {isActive && <span className="absolute left-0 top-1.5 bottom-1.5 w-0.5 rounded-r bg-indigo-400" />}
                <Icon size={20} />
              </button>
            );
          })}
        </div>

        {/* Tablet slide-over backdrop so sidebars never crush the Chat/Editor canvas */}
        {isTablet && tabletDrawerOpen && (
          <div
            className="absolute inset-y-0 right-0 left-12 z-20 bg-black/50 backdrop-blur-[1px]"
            onClick={() => setTabletDrawerOpen(false)}
            aria-hidden="true"
          />
        )}

        {/* Primary Side Bar (switches by view). On Phone: full-width pane.
            On Tablet (768-1179px): slide-over drawer. On Desktop: docked in IDE mode, hidden in Chat Focus mode. */}
        <div
          className={cn(
            'border-r border-white/10 bg-[#0c1120] flex-col min-h-0 w-full shrink-0',
            isTablet
              ? tabletDrawerOpen
                ? 'flex absolute inset-y-0 left-12 z-30 w-80 max-w-[82vw] shadow-2xl'
                : 'hidden'
              : layoutMode === 'chat' && !isPhone
                ? 'hidden'
                : activeView === 'artifacts'
                  ? 'md:flex-1 md:w-auto md:max-w-none md:border-r-0'
                  : 'md:w-80 md:max-w-[78vw]',
            !isTablet && (mobilePane === 'panel' ? 'flex flex-1 md:flex-none' : 'hidden md:flex'),
            !isTablet && layoutMode === 'chat' && !isPhone ? 'md:hidden' : '',
            activeView === 'artifacts' && mobilePane === 'panel' && !isTablet && layoutMode !== 'chat' ? 'md:flex' : '',
          )}
        >
          {activeView === 'explorer' && (
            <>
              <div
                ref={breadcrumbRef}
                aria-label="Folder path"
                data-testid="ws-phone-breadcrumbs"
                className="md:hidden flex items-center gap-0.5 px-2 py-1 text-xs text-slate-400 border-b border-white/5 overflow-x-auto whitespace-nowrap custom-scrollbar"
              >
                {breadcrumbs.map((b, i) => {
                  const path = i === 0 ? '.' : breadcrumbs.slice(1, i + 1).join('/');
                  const last = i === breadcrumbs.length - 1;
                  return (
                    <span key={path} className="flex items-center shrink-0">
                      {i > 0 && <ChevronRight size={12} className="mx-0.5 text-slate-600" />}
                      <button
                        type="button"
                        onClick={() => void loadDir(path)}
                        aria-label={i === 0 ? 'Workspace root' : `Open ${path}`}
                        aria-current={last ? 'page' : undefined}
                        className={cn(
                          'inline-flex min-h-11 items-center gap-1 rounded-lg px-2 text-xs',
                          last ? 'text-slate-100' : 'text-slate-400 hover:bg-white/10 hover:text-white',
                        )}
                      >
                        {i === 0 ? <Home size={15} /> : b}
                      </button>
                    </span>
                  );
                })}
              </div>
              <div className="hidden md:flex min-h-8 shrink-0 items-center gap-0.5 px-2 pointer-coarse:min-h-11 text-xs text-slate-400 border-b border-white/5 overflow-x-auto whitespace-nowrap custom-scrollbar">
                {breadcrumbs.map((b, i) => (
                  <span key={i} className="flex items-center">
                    {i > 0 && <ChevronRight size={12} className="mx-0.5 text-slate-600" />}
                    <button
                      type="button"
                      onClick={() => void loadDir(i === 0 ? '.' : breadcrumbs.slice(1, i + 1).join('/'))}
                      aria-label={i === 0 ? 'Top folder' : undefined}
                      className={cn(
                        'inline-flex min-h-7 items-center rounded px-1 pointer-coarse:min-h-11 hover:bg-white/10 hover:text-white',
                        i === breadcrumbs.length - 1 && 'text-slate-200',
                      )}
                    >
                      {i === 0 ? <Home size={13} /> : b}
                    </button>
                  </span>
                ))}
              </div>
              <div className="md:hidden flex items-center gap-1 px-2 py-1.5 border-b border-white/5">
                {currentPath !== '.' && (
                  <button
                    onClick={() => {
                      const parent = currentPath.includes('/')
                        ? currentPath.slice(0, currentPath.lastIndexOf('/'))
                        : '.';
                      void loadDir(parent);
                    }}
                    className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center"
                    title="Up one level"
                    aria-label="Up one level"
                  >
                    <ChevronUp size={19} />
                  </button>
                )}
                <button
                  onClick={() => setPhoneSheet('folder')}
                  className="p-1.5 text-slate-300 hover:text-white hover:bg-white/10 rounded pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center"
                  title="New or upload"
                  aria-label="New or upload"
                >
                  <Plus size={20} />
                </button>
                <button
                  onClick={() => void loadDir(currentPath)}
                  className="p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 rounded"
                  title="Refresh"
                  aria-label="Refresh folder"
                >
                  <RefreshCw size={18} className={loadingFiles ? 'animate-spin' : ''} />
                </button>
              </div>
              <div className="hidden md:flex flex-wrap items-center gap-1 px-2 py-1.5 border-b border-white/5">
                <button onClick={() => loadDir(currentPath)} className="p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 rounded" title="Refresh">
                  <RefreshCw size={15} className={loadingFiles ? 'animate-spin' : ''} />
                </button>
                <button onClick={() => createNew('file')} className="p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 rounded" title="New file">
                  <FilePlus size={15} />
                </button>
                <button onClick={() => createNew('folder')} className="p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 rounded" title="New folder">
                  <FolderPlus size={15} />
                </button>
                <button
                  onClick={() => fileInputRef.current?.click()}
                  disabled={!!uploadProgress}
                  className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded disabled:opacity-40 pointer-coarse:min-h-11 pointer-coarse:min-w-11 flex items-center justify-center"
                  title="Upload files"
                  aria-label="Upload files"
                >
                  <Upload size={15} />
                </button>
                {canPickFolders && (
                  <button
                    onClick={() => folderInputRef.current?.click()}
                    disabled={!!uploadProgress}
                    className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded disabled:opacity-40 pointer-coarse:min-h-11 pointer-coarse:min-w-11 flex items-center justify-center"
                    title="Upload a folder (with all its subfolders)"
                    aria-label="Upload folder"
                  >
                    <FolderUp size={15} />
                  </button>
                )}
                <div className="mx-1 h-5 w-px bg-white/10" />
                <button
                  onClick={() => setPullNotesOpen(true)}
                  className="p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 rounded"
                  title="Pull notes into this workspace"
                  aria-label="Pull notes"
                  data-testid="ws-pull-notes-btn"
                >
                  <Download size={15} />
                </button>
                <button
                  onClick={() => setImportNextcloudOpen(true)}
                  className="p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 rounded"
                  title="Import from Nextcloud"
                  aria-label="Import from Nextcloud"
                  data-testid="ws-import-nextcloud-btn"
                >
                  <CloudDownload size={15} />
                </button>
                {currentPath !== '.' && (
                  <button
                    onClick={() => {
                      const parent = currentPath.includes('/')
                        ? currentPath.slice(0, currentPath.lastIndexOf('/'))
                        : '.';
                      loadDir(parent);
                    }}
                    className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded ml-auto pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center"
                    title="Up one level"
                  >
                    <ChevronUp size={15} />
                  </button>
                )}
              </div>
              <input ref={fileInputRef} type="file" multiple className="hidden" onChange={onUpload} data-testid="ws-upload-files" />
              <input
                ref={(el) => {
                  folderInputRef.current = el;
                  // React does not type webkitdirectory; set it on the element.
                  if (el) el.setAttribute('webkitdirectory', '');
                }}
                type="file"
                multiple
                className="hidden"
                onChange={onUpload}
                data-testid="ws-upload-folder"
              />
              {uploadProgress && (
                <div className="px-2 py-1.5 border-b border-white/5 text-xs text-slate-400" role="status">
                  <div className="flex justify-between mb-1">
                    <span>Uploading...</span>
                    <span>
                      {uploadProgress.total ? Math.round((uploadProgress.sent / uploadProgress.total) * 100) : 100}%
                    </span>
                  </div>
                  <div className="h-1 rounded bg-white/10 overflow-hidden">
                    <div
                      className="h-full bg-indigo-500 transition-[width]"
                      style={{ width: `${uploadProgress.total ? (uploadProgress.sent / uploadProgress.total) * 100 : 100}%` }}
                    />
                  </div>
                </div>
              )}
              <div
                className={cn(
                  'relative flex-1 overflow-y-auto custom-scrollbar py-1',
                  dropActive && 'outline-2 outline-dashed outline-indigo-400 -outline-offset-4 bg-indigo-500/5',
                )}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setCtxMenu({ x: e.clientX, y: e.clientY, entry: null });
                }}
                {...dropHandlers}
                data-testid="ws-drop-zone"
              >
                {dropActive && (
                  <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center text-xs text-indigo-200">
                    Drop files or folders to upload into {currentPath === '.' ? 'the workspace root' : currentPath}
                  </div>
                )}
                {loadingFiles && entries.length === 0 ? (
                  <div className="flex items-center justify-center py-8 text-slate-500 text-sm">
                    <Loader2 size={16} className="animate-spin mr-2" /> Loading...
                  </div>
                ) : entries.length === 0 ? (
                  <div className="px-3 py-8 text-center text-slate-600 text-xs">Empty folder</div>
                ) : (
                  entries.map((entry) => {
                    const detail = [
                      !entry.is_dir && entry.size != null ? formatBytes(entry.size) : '',
                      formatModified(entry.mtime),
                    ]
                      .filter(Boolean)
                      .join(' | ');
                    return (
                      <div
                        key={entry.path}
                        className={cn(
                          'group flex cursor-pointer hover:bg-white/5',
                          isPhone ? 'min-h-12 items-center gap-3 px-3 py-2' : 'items-center gap-2 px-3 py-1.5 pointer-coarse:min-h-11 text-sm',
                          activeTab === entry.path && 'bg-indigo-500/15',
                        )}
                        onClick={() => openFile(entry)}
                        onContextMenu={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setCtxMenu({ x: e.clientX, y: e.clientY, entry });
                        }}
                      >
                        {entry.is_dir ? (
                          <Folder size={isPhone ? 18 : 15} className="text-amber-400/80 shrink-0" />
                        ) : (
                          <FileIcon size={isPhone ? 18 : 15} className="text-slate-400 shrink-0" />
                        )}
                        <div className="min-w-0 flex-1">
                          <div className={cn('flex items-center gap-1.5', isPhone && 'text-[15px] leading-5 text-slate-100')}>
                            <span className={cn('[overflow-wrap:anywhere] min-w-0', !isPhone && 'flex-1')} title={entry.name}>
                              {entry.name}
                            </span>
                            {modifiedPaths.has(entry.path) && (
                              <span
                                className="shrink-0 text-xs font-bold px-1 rounded bg-amber-500/20 text-amber-300"
                                title="Uncommitted changes"
                              >
                                {modifiedPaths.get(entry.path)}
                              </span>
                            )}
                            {origins[entry.path] && (
                              <span
                                className="shrink-0 rounded bg-sky-500/15 px-1.5 py-0.5 text-xs text-sky-200"
                                title={
                                  origins[entry.path].source_kind === 'nextcloud'
                                    ? `Copied from Nextcloud: ${origins[entry.path].source_path}`
                                    : `Copied from Notes: ${origins[entry.path].source_path}`
                                }
                                data-testid={`origin-badge-${entry.path}`}
                              >
                                {origins[entry.path].source_kind === 'nextcloud' ? 'Nextcloud copy' : 'Note copy'}
                              </span>
                            )}
                          </div>
                          {isPhone && detail && (
                            <div className="break-all text-xs text-slate-500">{detail}</div>
                          )}
                        </div>
                        {!isPhone && !entry.is_dir && entry.size != null && (
                          <span className="text-xs text-slate-600">{formatBytes(entry.size)}</span>
                        )}
                        {isPhone ? (
                          <button
                            type="button"
                            aria-label={`Actions for ${entry.name}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              setSheetEntry(entry);
                              setPhoneSheet('row');
                            }}
                            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-white/10 hover:text-white"
                          >
                            <MoreHorizontal size={20} />
                          </button>
                        ) : (
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              deleteEntry(entry);
                            }}
                            className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100 p-1 pointer-coarse:min-h-9 pointer-coarse:min-w-9 flex items-center justify-center text-slate-500 hover:text-red-400 rounded"
                            title="Delete"
                          >
                            <Trash2 size={13} />
                          </button>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </>
          )}

          {activeView === 'artifacts' && (
            <WorkspaceArtifactsPanel
              workspace={workspace}
              isAdmin={isAdmin}
              onOpenFile={(path) => {
                void openFile({
                  path,
                  name: path.split('/').pop() || path,
                  is_dir: false,
                } as WorkspaceFileEntry);
              }}
            />
          )}

          {activeView === 'git' && (
            <GitPanel
              enabled={gitEnabled} capable={hasGit} status={gitStatus} log={gitLog} busy={gitBusy} message={commitMsg} onMessage={setCommitMsg}
              onRefresh={() => void refreshGit()} onDiff={() => void gitDiffView()} onFetch={() => void gitFetch()} onCommit={() => void gitCommit()} onPush={() => void gitPush()}
              onOpen={(path) => void openByPath(path)}
            />
          )}

          {activeView === 'terminal' && terminalPosition === 'sidebar' && (
            <div className="flex-1 flex flex-col min-h-0 bg-[#0b0f1a]">
              <div className="flex items-center justify-between px-3 py-1.5 border-b border-white/5 bg-[#0d1222]">
                <span className="text-xs uppercase tracking-wide text-slate-400 font-semibold">Terminal</span>
                <button
                  onClick={() => {
                    setTerminalPosition('bottom');
                    setTerminalOpen(true);
                    setActiveView('explorer');
                  }}
                  className="p-1 text-slate-400 hover:text-white rounded"
                  title="Move Panel to Bottom"
                >
                  <ChevronUp size={14} />
                </button>
              </div>
              <div className="flex-1 min-h-0">
                <TerminalPane workspace={workspace} />
              </div>
            </div>
          )}

          {activeView === 'tools' && (
            <div className="flex-1 overflow-y-auto custom-scrollbar p-3 flex flex-col gap-3">
              <div className="text-xs uppercase tracking-wide text-slate-500">Tools</div>
              <WorkspaceStudio workspaceId={workspace.id} workspace={workspace} isAdmin={isAdmin} first={mode.part} />
              <button onClick={runLint} disabled={toolBusy} className="flex items-center justify-center gap-1.5 py-2 text-sm rounded bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40">
                {toolBusy ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
                Lint {activeTab ? 'file' : 'workspace'}
              </button>
              <button
                onClick={() => void syncNextcloud()}
                disabled={toolBusy || !workspace.nextcloud_path}
                className="flex items-center justify-center gap-1.5 py-2 text-sm rounded bg-white/5 hover:bg-white/10 disabled:opacity-40 pointer-coarse:min-h-11"
                title={workspace.nextcloud_path ? `<-> ${workspace.nextcloud_path}` : 'No Nextcloud folder configured'}
              >
                <CloudUpload size={14} /> {usesNextcloud ? 'Sync with Nextcloud' : 'Back up to Nextcloud'}
              </button>
              {workspace.nextcloud_path && (
                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={() => void syncNextcloud('push')}
                    disabled={toolBusy}
                    className="py-1.5 text-xs rounded bg-white/5 hover:bg-white/10 disabled:opacity-40 pointer-coarse:min-h-11"
                    title="Make Nextcloud match this workspace (never downloads)"
                  >
                    Push only
                  </button>
                  <button
                    onClick={() => void syncNextcloud('pull')}
                    disabled={toolBusy}
                    className="py-1.5 text-xs rounded bg-white/5 hover:bg-white/10 disabled:opacity-40 pointer-coarse:min-h-11"
                    title="Make this workspace match Nextcloud (never uploads)"
                  >
                    Pull only
                  </button>
                </div>
              )}
              {workspace.nextcloud_path && (
                <div className="text-xs text-slate-500" data-testid="ws-sync-status">
                  {syncInfo.at ? (
                    <>
                      Last sync {new Date(syncInfo.at).toLocaleString()}:{' '}
                      <span
                        className={cn(
                          syncInfo.status === 'ok' && 'text-emerald-400',
                          syncInfo.status === 'conflicts' && 'text-amber-400',
                          syncInfo.status === 'error' && 'text-red-400',
                        )}
                      >
                        {syncInfo.status}
                      </span>
                      {syncInfo.error && <div className="text-red-400/80 break-words">{syncInfo.error}</div>}
                    </>
                  ) : (
                    'Never synced'
                  )}
                </div>
              )}

              <div className="rounded-xl border border-indigo-500/20 bg-indigo-500/5 p-3 flex flex-col gap-2" data-testid="ws-esphome-studio">
                <div className="flex items-center justify-between text-xs uppercase tracking-wide text-indigo-300 font-semibold">
                  <span>ESPHome Studio</span>
                  <Cpu size={14} />
                </div>
                <p className="text-xs text-slate-400">
                  Edit configurations, test YAML syntax and platform components, use Jarvis for assistance, and flash OTA.
                </p>
                <button
                  type="button"
                  onClick={() => void testEsphomeConfig()}
                  disabled={!active?.path?.endsWith('.yaml') && !active?.path?.endsWith('.yml')}
                  className="flex items-center justify-center gap-1.5 py-1.5 text-xs rounded bg-emerald-600/20 text-emerald-300 hover:bg-emerald-600/30 disabled:opacity-40"
                  data-testid="ws-tools-esphome-validate"
                >
                  <CheckCircle2 size={13} /> Validate Active YAML
                </button>
                <button
                  type="button"
                  onClick={() => askJarvisEsphome()}
                  disabled={!active}
                  className="flex items-center justify-center gap-1.5 py-1.5 text-xs rounded bg-fuchsia-600/20 text-fuchsia-300 hover:bg-fuchsia-600/30 disabled:opacity-40"
                  data-testid="ws-tools-esphome-jarvis"
                >
                  <MessageSquare size={13} /> Ask Jarvis to Edit
                </button>
                {isAdmin && (
                  <button
                    type="button"
                    onClick={() => {
                      if (active?.path?.endsWith('.bin')) setFlashPath(active.path);
                      setShowFlashModal(true);
                    }}
                    className="flex items-center justify-center gap-1.5 py-1.5 text-xs rounded bg-amber-600/20 text-amber-300 hover:bg-amber-600/30"
                    data-testid="ws-tools-esphome-flash"
                  >
                    <Zap size={13} /> Flash to ESPHome Device
                  </button>
                )}
              </div>
              {toolOutput && (
                <pre className="text-xs font-mono bg-black/40 rounded p-2 max-h-[60vh] overflow-y-auto custom-scrollbar whitespace-pre-wrap text-slate-300">
                  {toolOutput}
                </pre>
              )}
            </div>
          )}

          {activeView === 'integrations' && (
            <WorkspaceIntegrationsPanel
              workspaceId={workspace.id}
              snapshot={integrations}
              loading={integrationsLoading}
              selectedModel={selectedModel}
              onSelectModel={setSelectedModel}
              onRefresh={() => void loadIntegrations()}
              onStartChat={(prompt, mode) => {
                setTabletDrawerOpen(false);
                setLayoutMode('chat');
                void startChat(prompt, mode);
              }}
              onOpenSecrets={() => setShowSecrets(true)}
              onServiceAction={(action) => {
                if (action === 'pull_notes') {
                  setPullNotesOpen(true);
                  return;
                }
                setLayoutMode('ide');
                setActiveView('tools');
                if (isTablet) setTabletDrawerOpen(true);
                if (isPhone) setMobilePane('panel');
              }}
            />
          )}

          {activeView === 'chat' && (
            <div className="flex-1 min-h-0 flex flex-col">
              <div className="px-3 py-2 border-b border-white/5 flex items-center gap-2">
                <MessageSquare size={15} className="text-fuchsia-300" />
                <span className="text-xs font-semibold text-slate-200">Chats</span>
                <span className="text-xs text-slate-500">each opens as a tab</span>
              </div>
              <div className="border-b border-white/10 p-2">
                <ChatComposer
                  onSend={(message, mode) => void startChat(message, mode)}
                  workspacePrivacy={workspacePrivacy}
                  compact
                />
                {mode.asks.length > 0 ? (
                  <div className="mt-2 flex flex-col gap-1.5" aria-label="Suggestions">
                    {mode.asks.map((ask) => (
                      <button
                        key={ask}
                        type="button"
                        onClick={() => void startChat(ask, 'auto')}
                        className="min-h-9 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-left text-xs text-slate-200 transition-colors hover:bg-white/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 pointer-coarse:min-h-11"
                      >
                        {ask}
                      </button>
                    ))}
                  </div>
                ) : null}
              </div>
              <div className="flex-1 overflow-y-auto custom-scrollbar p-2 space-y-1" aria-label="Chats in this workspace">
                {chatsLoading && chats.length === 0 ? (
                  <div className="flex items-center justify-center py-6 text-slate-500 text-sm">
                    <Loader2 size={16} className="animate-spin mr-2" /> Loading...
                  </div>
                ) : chats.length === 0 ? (
                  <p className="px-3 py-6 text-center text-slate-600 text-xs">No chats yet. Ask something above to start one.</p>
                ) : (
                  chats.map((c) => (
                    <div
                      key={c.id}
                      className={cn(
                        'group flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs cursor-pointer',
                        activeTab === `chat:${c.id}` ? 'bg-fuchsia-500/10 text-white' : 'text-slate-300 hover:bg-white/5',
                      )}
                      onClick={() => openChatTab(c.id, c.title)}
                    >
                      {runningChats.has(c.id) ? (
                        <Loader2 size={12} className="shrink-0 animate-spin text-fuchsia-300" />
                      ) : (
                        <MessageSquare size={12} className="shrink-0 text-slate-500" />
                      )}
                      <span className="flex-1 break-words min-w-0">{c.title}</span>
                      <span className="shrink-0 text-xs text-slate-600">{c.message_count ?? 0}</span>
                      <button
                        type="button"
                        aria-label={`Delete chat ${c.title}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          void deleteChat(c.id);
                        }}
                        className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100 p-0.5 pointer-coarse:min-h-9 pointer-coarse:min-w-9 flex items-center justify-center text-slate-500 hover:text-red-400 rounded"
                      >
                        <X size={12} />
                      </button>
                    </div>
                  ))
                )}

                <div className="pt-3">
                  <div className="flex items-center justify-between px-1 pb-1">
                    <p className="text-xs uppercase tracking-wide text-slate-500">Raven missions</p>
                    <button
                      type="button"
                      onClick={() => setShowLiveMission((v) => !v)}
                      className="text-xs text-indigo-300 hover:text-indigo-200"
                      aria-label="Toggle live mission panel"
                    >
                      {showLiveMission ? 'Hide live' : 'Live mission'}
                    </button>
                  </div>
                  {showLiveMission && (
                    <div className="mb-2">
                      <WorkspaceLiveMissionPanel workspaceId={workspace.id} />
                    </div>
                  )}
                  {missionsLoading ? (
                    <div className="flex items-center justify-center py-4 text-slate-500 text-xs">
                      <Loader2 size={14} className="animate-spin mr-2" /> Loading...
                    </div>
                  ) : missions.length === 0 ? (
                    <p className="px-2 py-2 text-xs text-slate-600">No missions yet. Pick Raven in a chat to start one.</p>
                  ) : (
                    missions.map((m) => (
                      <div key={m.id} className={cn('mb-1.5 rounded border border-white/10 p-2 text-xs', m.id === statusMission?.id && 'border-indigo-500/40 bg-indigo-500/5')}>
                        <div className="flex items-center justify-between mb-1">
                          <span className="font-semibold text-slate-200">#{m.id}</span>
                          <span className="text-xs uppercase text-slate-500">{m.status}</span>
                        </div>
                        <div className="text-slate-400 line-clamp-2">{m.proposed_mission}</div>
                        {m.last_llm_reply && (
                          <div className="mt-1.5 text-xs text-slate-300 bg-black/30 rounded p-1.5 max-h-24 overflow-y-auto custom-scrollbar whitespace-pre-wrap">
                            {m.last_llm_reply.slice(0, 400)}
                            {m.last_llm_reply.length > 400 && '...'}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                  {missions.length > 0 && (
                    <div className="flex gap-2 pt-1">
                      <input
                        value={refineInput}
                        onChange={(e) => setRefineInput(e.target.value)}
                        aria-label="Refine last mission"
                        placeholder={`Refine last mission #${missions[0].id}...`}
                        className="flex-1 bg-black/40 border border-white/10 rounded-lg px-2 py-1.5 text-xs text-white placeholder-slate-600 focus:border-indigo-500 outline-none"
                      />
                      <button
                        onClick={refineLastMission}
                        disabled={refineBusy || !refineInput.trim()}
                        className="px-3 rounded-lg bg-white/10 hover:bg-white/20 disabled:opacity-40 text-xs text-slate-200"
                      >
                        Refine
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Editor / Preview. On a phone this is the "editor" pane and the
            sidebar is hidden; on desktop both stay side by side. */}
        <div
          className={cn(
            'flex-1 min-w-0 flex-col bg-[#0a0e1a]',
            mobilePane === 'editor' ? 'flex' : activeView === 'artifacts' ? 'hidden' : 'hidden md:flex',
          )}
        >
          <div className="flex-1 min-h-0 flex flex-col">
          {showDiff ? (
            <div className="flex-1 min-h-0 flex flex-col">
              <div className="flex items-center justify-between px-3 py-1.5 border-b border-white/10 bg-[#0c1120]">
                <div className="flex items-center gap-2 min-w-0">
                  <GitPullRequest size={14} className="text-indigo-400 shrink-0" />
                  <span className="text-sm text-slate-300 break-words min-w-0">Git Diff: working tree vs HEAD</span>
                </div>
                <button
                  onClick={() => setShowDiff(false)}
                  className="flex items-center gap-1 px-2.5 py-1.5 text-xs rounded bg-white/10 hover:bg-white/20 text-slate-200"
                >
                  <X size={13} /> Close
                </button>
              </div>
              <div className="flex-1 min-h-0">
                {diffText ? (
                  <CodeEditor value={diffText} readOnly language="diff" height="100%" />
                ) : (
                  <div className="flex items-center justify-center h-full text-slate-600 text-sm">
                    No changes to show
                  </div>
                )}
              </div>
            </div>
          ) : active ? (
            <>
              {/* Phone header: a clear way back and the file name, with Save
                  kept close and every other action folded into an overflow sheet. */}
              {mobilePane === 'editor' && (
                <div
                  data-testid="ws-phone-editor-header"
                  className="flex shrink-0 items-center gap-1 border-b border-white/10 bg-[#0c1120] px-1.5 py-1 md:hidden"
                >
                  {active.kind === 'chat' ? (
                    <button
                      type="button"
                      onClick={() => {
                        setActiveView('chat');
                        setMobilePane('panel');
                      }}
                      aria-label="Back to Chats"
                      className="flex min-h-11 shrink-0 items-center gap-0.5 rounded-lg px-1.5 text-slate-300 hover:bg-white/10 hover:text-white"
                    >
                      <ChevronLeft size={18} />
                      <span className="text-xs font-semibold">Chats</span>
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setMobilePane('panel')}
                      aria-label="Back to Files"
                      className="flex min-h-11 shrink-0 items-center gap-0.5 rounded-lg px-1.5 text-slate-300 hover:bg-white/10 hover:text-white"
                    >
                      <ChevronLeft size={18} />
                      <span className="text-xs font-semibold">Files</span>
                    </button>
                  )}
                  {active.kind === 'chat' ? (
                    <MessageSquare size={16} className="shrink-0 text-fuchsia-300" />
                  ) : (
                    <FileText size={16} className="shrink-0 text-indigo-400" />
                  )}
                  <span className="min-w-0 flex-1 text-sm leading-tight text-slate-200 [overflow-wrap:anywhere]" title={active.kind === 'chat' ? active.content : active.path}>
                    {active.kind === 'chat' ? active.content || 'Chat' : active.path.split('/').pop()}
                  </span>
                  {active.dirty && <span className="shrink-0 text-xs text-amber-400">*</span>}
                  {canSaveActive && (
                    <button
                      type="button"
                      onClick={saveActive}
                      disabled={saving || !active.dirty}
                      className="flex min-h-11 shrink-0 items-center gap-1 rounded-lg bg-indigo-600 px-2.5 text-xs font-medium text-white disabled:opacity-40"
                    >
                      {saving ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />}
                      Save
                    </button>
                  )}
                  {active.kind !== 'chat' && (
                    <button
                      type="button"
                      onClick={() => setPhoneSheet('editor')}
                      aria-label="File actions"
                      className="flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-lg text-slate-300 hover:bg-white/10 hover:text-white"
                    >
                      <MoreHorizontal size={20} />
                    </button>
                  )}
                </div>
              )}
              {/* Tab bar */}
              <div className="flex items-stretch bg-[#0c1120] border-b border-white/10 overflow-x-auto custom-scrollbar shrink-0">
                {tabs.map((t) => (
                  <div
                    key={t.path}
                    onClick={() => setActiveTab(t.path)}
                    className={cn(
                      'group flex items-center gap-1.5 pl-3 pr-2 py-2 pointer-coarse:min-h-11 text-xs cursor-pointer border-r border-white/10 whitespace-nowrap',
                      activeTab === t.path ? 'bg-[#0a0e1a] text-white' : 'text-slate-400 hover:bg-white/5',
                    )}
                    title={t.kind === 'chat' ? t.content : t.path}
                  >
                    {t.kind === 'chat' ? (
                      runningChats.has(t.path.slice(5)) ? (
                        <Loader2 size={13} className="text-fuchsia-300 shrink-0 animate-spin" />
                      ) : (
                        <MessageSquare size={13} className="text-fuchsia-300 shrink-0" />
                      )
                    ) : t.kind === 'image' ? (
                      <ImageIcon size={13} className="text-indigo-400 shrink-0" />
                    ) : t.kind === 'audio' || t.kind === 'video' ? (
                      <Music size={13} className="text-indigo-400 shrink-0" />
                    ) : (
                      <FileText size={13} className="text-indigo-400 shrink-0" />
                    )}
                    <span className="w-max max-w-[18em] shrink-0 whitespace-normal text-left leading-snug [overflow-wrap:anywhere]">{t.kind === 'chat' ? t.content || 'Chat' : t.path.split('/').pop()}</span>
                    {t.dirty && (
                      <span className="text-amber-400 text-xs leading-tight" title="Unsaved changes">
                        *
                      </span>
                    )}
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        closeTab(t.path);
                      }}
                      className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100 p-0.5 pointer-coarse:min-h-8 pointer-coarse:min-w-8 flex items-center justify-center text-slate-500 hover:text-red-400 rounded"
                      title="Close tab"
                    >
                      <X size={12} />
                    </button>
                  </div>
                ))}
              </div>

              {active.truncated && (active.kind === 'text' || active.kind === 'markdown') && (
                <div
                  data-testid="ws-truncated-banner"
                  role="alert"
                  className="flex shrink-0 flex-col gap-2 border-b border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-200 sm:flex-row sm:items-center sm:justify-between"
                >
                  <span className="min-w-0">Showing the first 200 KB of {formatBytes(active.size) || 'unknown size'}  -  read-only.</span>
                  <button
                    type="button"
                    onClick={() => void downloadFile()}
                    className="min-h-11 shrink-0 rounded-lg border border-amber-400/40 px-3 py-2 text-sm font-semibold text-amber-100 hover:bg-amber-400/10 md:min-h-0 md:py-1"
                  >
                    Download full file
                  </button>
                </div>
              )}

              {active.kind === 'chat' ? null : active.kind === 'image' ? (
                <>
                  <div className="hidden md:flex items-center justify-between px-3 py-1.5 border-b border-white/10 bg-[#0c1120]">
                    <div className="flex items-center gap-2 min-w-0">
                      <ImageIcon size={14} className="text-indigo-400 shrink-0" />
                      <span className="text-sm text-slate-300 truncate">{active.path}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button onClick={downloadImage} className="flex items-center justify-center p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 text-slate-400 hover:text-white hover:bg-white/10 rounded" title="Download">
                        <Download size={15} />
                      </button>
                    </div>
                  </div>
                  <div className="flex-1 min-h-0 flex flex-col lg:flex-row">
                    <div className="flex-1 min-w-0 min-h-0 flex items-center justify-center bg-black/40 p-4 overflow-auto">
                      {active.imageUrl ? (
                        <ImageViewer key={active.imageUrl} url={active.imageUrl} name={active.path} />
                      ) : (
                        <span className="text-sm text-slate-600">No preview</span>
                      )}
                    </div>
                    <div className="w-full lg:w-80 shrink-0 max-h-[45dvh] lg:max-h-none border-t lg:border-t-0 lg:border-l border-white/10 bg-[#0c1120] overflow-y-auto custom-scrollbar p-3 flex flex-col gap-3">
                      <div className="flex items-center gap-1.5 text-xs uppercase tracking-wide text-slate-500">
                        <Wand2 size={13} className="text-indigo-400" /> Stable Diffusion
                      </div>
                      <AiCapabilityStrip
                        capabilities={aiCaps}
                        loading={aiCapsLoading}
                        onRefresh={() => void refetchAiCaps()}
                      />
                      <textarea
                        value={sdPrompt}
                        onChange={(e) => setSdPrompt(e.target.value)}
                        aria-label="Image prompt"
                        placeholder="Prompt for generate / edit / face swap..."
                        rows={3}
                        className="w-full bg-black/40 border border-white/10 rounded-lg px-2 py-1.5 text-xs text-white placeholder-slate-600 focus:border-indigo-500 outline-none resize-none"
                      />
                      {imageModels.length > 0 && (
                        <select
                          value={sdModel}
                          onChange={(e) => setSdModel(e.target.value)}
                          aria-label="Image model"
                          className="w-full bg-black/40 border border-white/10 rounded-lg px-2 py-1.5 text-xs text-white focus:border-indigo-500 outline-none"
                        >
                          {imageModels.map((m) => (
                            <option key={m} value={m}>{m}</option>
                          ))}
                        </select>
                      )}
                      <select
                        value={sdSize}
                        onChange={(e) => setSdSize(e.target.value)}
                        className="w-full bg-black/40 border border-white/10 rounded-lg px-2 py-1.5 text-xs text-white focus:border-indigo-500 outline-none"
                        aria-label="Output size"
                      >
                        <option value="">Keep source size</option>
                        <option value="960x720">960x720</option>
                        <option value="1024x1024">1024x1024</option>
                        <option value="1280x960">1280x960</option>
                        <option value="2048x1536">2048x1536</option>
                      </select>
                      <div className="text-xs uppercase tracking-wide text-slate-500">Restyle presets</div>
                      <div className="flex flex-wrap gap-1.5">
                        {RESTYLE_PRESETS.map((p) => (
                          <button
                            key={p.label}
                            onClick={() => void runRestyle(p.prompt)}
                            disabled={sdBusy}
                            className="px-2 py-1 text-xs rounded-full bg-white/5 hover:bg-indigo-500/30 disabled:opacity-40 text-slate-200 border border-white/10 transition-colors"
                            title={p.prompt}
                          >
                            {p.label}
                          </button>
                        ))}
                      </div>
                      <button
                        onClick={() => runImageTask('txt2img')}
                        disabled={sdBusy || !sdPrompt.trim()}
                        className="flex items-center justify-center gap-1.5 py-2 text-xs rounded bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-white"
                      >
                        <Wand2 size={13} /> Generate (txt2img)
                      </button>
                      <button
                        onClick={() => runImageTask('img2img')}
                        disabled={sdBusy}
                        className="flex items-center justify-center gap-1.5 py-2 text-xs rounded bg-white/5 hover:bg-white/10 disabled:opacity-40 text-slate-200"
                      >
                        <Brush size={13} /> Edit image (img2img)
                      </button>
                      <button
                        onClick={() => runImageTask('upscale')}
                        disabled={sdBusy}
                        className="flex items-center justify-center gap-1.5 py-2 text-xs rounded bg-white/5 hover:bg-white/10 disabled:opacity-40 text-slate-200"
                      >
                        <Maximize2 size={13} /> Upscale
                      </button>
                      <div className="mt-1 border-t border-white/10 pt-3">
                        <div className="flex items-center gap-1.5 text-xs uppercase tracking-wide text-slate-500 mb-2">
                          <UserRound size={13} className="text-indigo-400" /> Face swap
                        </div>
                        <p className="text-xs text-slate-500 mb-2">
                          Copies the face from a second photo onto the image you have open.
                          Both photos stay in the workspace; the result opens automatically.
                        </p>
                        <select
                          value={faceDonor}
                          onChange={(e) => setFaceDonor(e.target.value)}
                          aria-label="Donor face photo"
                          disabled={sdBusy || donorImages.length === 0}
                          className="w-full rounded bg-black/40 border border-white/10 px-2 py-2 text-xs text-slate-200 disabled:opacity-40 min-h-11 pointer-coarse:min-h-11"
                        >
                          <option value="">
                            {donorImages.length === 0
                              ? 'No other image in this folder'
                              : 'Donor photo (whose face to copy)'}
                          </option>
                          {donorImages.map((e) => (
                            <option key={e.path} value={e.path}>
                              {e.name}
                            </option>
                          ))}
                        </select>
                        <button
                          onClick={() => void runFaceSwap()}
                          disabled={sdBusy || !faceDonor || !active || swapBlocked}
                          title={
                            swapBlocked
                              ? swapCap?.detail ?? 'This image backend does not accept a second image.'
                              : !active
                                ? 'Open the photo you want to keep first'
                                : !faceDonor
                                  ? 'Choose the donor photo to copy the face from'
                                  : 'Copy the donor face onto the open photo'
                          }
                          className="mt-2 w-full flex items-center justify-center gap-1.5 py-2 text-xs rounded bg-white/5 hover:bg-white/10 disabled:opacity-40 text-slate-200 min-h-11 pointer-coarse:min-h-11"
                        >
                          {sdBusy ? <Loader2 size={13} className="animate-spin" /> : <UserRound size={13} />}
                          Swap face onto this image
                        </button>
                        {swapBlocked && (
                          <p className="mt-1 text-xs text-amber-300/80">
                            {swapCap?.detail ?? 'This image backend does not accept a second image.'}
                          </p>
                        )}
                        {!swapBlocked && swapCap?.available === null && (
                          <p className="mt-1 text-xs text-slate-500">
                            Unconfirmed: this backend may only accept one image. Try it; the answer
                            is recorded either way.
                          </p>
                        )}
                      </div>
                      <div className="mt-1 border-t border-white/10 pt-3">
                        <div className="flex items-center gap-1.5 text-xs uppercase tracking-wide text-slate-500 mb-2">
                          <UserRound size={13} className="text-emerald-400" /> New image, same face
                        </div>
                        <p className="text-xs text-slate-500 mb-2">
                          Describe a new scene and the people in this photo are re-drawn into it with
                          their faces kept. The face is held by instruction, so the closer the new
                          scene is to the original pose and lighting, the more it stays recognisable.
                        </p>
                        <input
                          value={faceKeepScene}
                          onChange={(e) => setFaceKeepScene(e.target.value)}
                          placeholder="e.g. on the deck of a boat at sunset"
                          aria-label="New scene for the face-preserving generate"
                          disabled={sdBusy}
                          className="w-full rounded bg-black/40 border border-white/10 px-2 py-2 text-xs text-slate-200 placeholder:text-slate-600 disabled:opacity-40 min-h-11 pointer-coarse:min-h-11"
                        />
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {FACE_PRESERVE_SUGGESTIONS.map((s) => (
                            <button
                              key={s}
                              onClick={() => setFaceKeepScene(s)}
                              disabled={sdBusy}
                              className="rounded-full bg-white/5 hover:bg-white/10 disabled:opacity-40 px-2.5 py-1.5 text-xs text-slate-300 min-h-11 pointer-coarse:min-h-11"
                            >
                              {s}
                            </button>
                          ))}
                        </div>
                        <select
                          value={faceKeepCount}
                          onChange={(e) => setFaceKeepCount(e.target.value as FaceCount)}
                          aria-label="How many people are in the photo"
                          disabled={sdBusy}
                          className="mt-2 w-full rounded bg-black/40 border border-white/10 px-2 py-2 text-xs text-slate-200 disabled:opacity-40 min-h-11 pointer-coarse:min-h-11"
                        >
                          <option value="auto">One or more people</option>
                          <option value="one">Just one person</option>
                          <option value="many">A group (keep each face distinct)</option>
                        </select>
                        <button
                          onClick={() => void runFacePreserve()}
                          disabled={sdBusy || !active}
                          title={!active ? 'Open the photo whose faces you want to keep first' : 'Create a new image keeping the faces'}
                          className="mt-2 w-full flex items-center justify-center gap-1.5 py-2 text-xs rounded bg-emerald-600/80 hover:bg-emerald-600 disabled:opacity-40 text-white min-h-11 pointer-coarse:min-h-11"
                        >
                          {sdBusy ? <Loader2 size={13} className="animate-spin" /> : <UserRound size={13} />}
                          Generate new image, keep the face
                        </button>
                      </div>
                      <div className="mt-1 border-t border-white/10 pt-3">
                        <div className="flex items-center gap-1.5 text-xs uppercase tracking-wide text-slate-500 mb-2">
                          <ScanText size={13} className="text-indigo-400" /> Read text (OCR)
                        </div>
                        <button
                          onClick={() => void runOcr()}
                          disabled={ocrBusy}
                          className="flex items-center justify-center gap-1.5 py-2 text-xs rounded bg-white/5 hover:bg-white/10 disabled:opacity-40 text-slate-200 w-full"
                        >
                          {ocrBusy ? <Loader2 size={13} className="animate-spin" /> : <ScanText size={13} />}
                          {ocrBusy ? 'Reading text...' : 'Extract text from image'}
                        </button>
                        {ocrResult && (
                          <div className="mt-2 rounded-lg bg-black/40 border border-white/10 p-2 text-xs text-slate-300">
                            {ocrResult.full_text ? (
                              <pre className="whitespace-pre-wrap font-sans text-slate-300 leading-relaxed">{ocrResult.full_text}</pre>
                            ) : (
                              <span className="text-slate-500">No text found</span>
                            )}
                            {(ocrResult.headline || ocrResult.subtext || ocrResult.badge) && (
                              <div className="mt-2 pt-2 border-t border-white/10 text-xs text-slate-500">
                                {ocrResult.headline && <div><span className="text-slate-400">Headline:</span> {ocrResult.headline}</div>}
                                {ocrResult.subtext && <div><span className="text-slate-400">Details:</span> {ocrResult.subtext}</div>}
                                {ocrResult.badge && <div><span className="text-slate-400">Badge:</span> {ocrResult.badge}</div>}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                      {sdBusy && (
                        <div className="flex items-center gap-1.5 text-xs text-slate-400">
                          <Loader2 size={13} className="animate-spin" /> Processing...
                        </div>
                      )}
                      <p className="text-xs text-slate-600 leading-relaxed">
                        Results are saved into the current folder and open automatically. Edit and Upscale use the selected image as the source; Face swap additionally uses the donor photo you pick.
                      </p>
                    </div>
                  </div>
                </>
              ) : active.kind === 'markdown' ? (
                <>
                  <div className="hidden md:flex items-center justify-between px-3 py-1.5 border-b border-white/10 bg-[#0c1120]">
                    <div className="flex items-center gap-2 min-w-0">
                      <FileText size={14} className="text-indigo-400 shrink-0" />
                      <span className="text-sm text-slate-300 truncate">{active.path}</span>
                      {active.dirty && <span className="text-xs text-amber-400">* unsaved</span>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        onClick={() => void toggleMarkdownRich()}
                        disabled={!!richBlockReason}
                        className={cn('px-2.5 py-1.5 text-xs font-medium rounded disabled:opacity-40 disabled:cursor-not-allowed', mdRichPaths[active.path] ? 'bg-indigo-600/30 text-indigo-300 hover:bg-indigo-600/50' : 'bg-white/10 hover:bg-white/20 text-slate-200')}
                        title={richBlockReason ?? (mdRichPaths[active.path] ? 'Switch to source view' : 'Switch to rich markdown editor')}
                      >
                        {mdRichPaths[active.path] ? 'Source' : 'Rich'}
                      </button>
                      <button onClick={() => void downloadFile()} disabled={!active} className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded disabled:opacity-30" title="Download"><Download size={15} /></button>
                      <button onClick={() => void saveFile()} disabled={!active.dirty || !canSaveActive || saving} className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-40" title="Save (Ctrl+S)">{saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save</button>
                    </div>
                  </div>
                  <div className="flex-1 min-h-0">
                    {mdRichPaths[active.path] ? (
                      <MarkdownEditor
                        key={active.path}
                        ref={markdownEditorRef}
                        workspaceId={workspace.id}
                        path={active.path}
                        initialMarkdown={active.content}
                        expectedSha={active.baseSha}
                        readOnly={active.truncated}
                        onChange={onEditorChange}
                        onSave={(md) => saveFile(md)}
                      />
                    ) : (
                      <MarkdownViewer key={active.path} value={active.content} onChange={onEditorChange} height="100%" readOnly={active.truncated} />
                    )}
                  </div>
                </>
              ) : active.kind === 'audio' || active.kind === 'video' ? (
                <>
                  <div className="hidden md:flex items-center justify-between px-3 py-1.5 border-b border-white/10 bg-[#0c1120]">
                    <div className="flex items-center gap-2 min-w-0">
                      <Music size={14} className="text-indigo-400 shrink-0" />
                      <span className="text-sm text-slate-300 truncate">{active.path}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button onClick={() => active.blobUrl && downloadBlobUrl(active.blobUrl, active.path)} disabled={!active.blobUrl} className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded disabled:opacity-30" title="Download"><Download size={15} /></button>
                    </div>
                  </div>
                  <div className="flex-1 min-h-0">
                    {active.blobUrl && <MediaViewer key={active.blobUrl} url={active.blobUrl} name={active.path} video={active.kind === 'video'} />}
                  </div>
                </>
              ) : active.kind === 'pdf' || active.kind === 'docx' || active.kind === 'xlsx' || active.kind === 'odf' || active.kind === 'other' ? (
                <>
                  <div className="hidden md:flex items-center justify-between px-3 py-1.5 border-b border-white/10 bg-[#0c1120]">
                    <div className="flex items-center gap-2 min-w-0">
                      <FileText size={14} className="text-indigo-400 shrink-0" />
                      <span className="text-sm text-slate-300 truncate">{active.path}</span>
                      {active.dirty && <span className="text-xs text-amber-400">* unsaved</span>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {(active.kind === 'docx' || active.kind === 'odf') && (
                        <button onClick={() => void saveDocumentTab()} disabled={saving || !active.dirty} className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-40" title="Save (Ctrl+S)">
                          {saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
                          Save
                        </button>
                      )}
                      {active.kind === 'xlsx' && active.path.toLowerCase().endsWith('.csv') && (
                        <button type="button" onClick={() => void editTableAsText(active.path)} className="rounded bg-white/10 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/20 pointer-coarse:min-h-11">
                          Edit as text
                        </button>
                      )}
                      <button onClick={() => active.blobUrl && downloadBlobUrl(active.blobUrl, active.path)} disabled={!active.blobUrl} className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded disabled:opacity-30" title="Download"><Download size={15} /></button>
                    </div>
                  </div>
                  {!isDocument(active) && (
                    <div className="flex-1 min-h-0">
                      {active.kind === 'pdf' && <Suspense fallback={null}><PdfViewer key={active.blobUrl} url={active.blobUrl ?? ''} /></Suspense>}
                      {active.kind === 'xlsx' && <ExcelViewer key={active.blobUrl} url={active.blobUrl ?? ''} name={active.path} />}
                      {active.kind === 'other' && active.blobUrl && <FilePreview key={active.blobUrl} url={active.blobUrl} name={active.path} />}
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div className="hidden md:flex items-center justify-between px-3 py-1.5 border-b border-white/10 bg-[#0c1120]">
                    <div className="flex items-center gap-2 min-w-0">
                      <FileText size={14} className="text-indigo-400 shrink-0" />
                      <span className="text-sm text-slate-300 truncate">{active.path}</span>
                      {active.dirty && <span className="text-xs text-amber-400">* unsaved</span>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button onClick={() => setVimMode((v) => !v)} className={cn('px-2.5 py-1.5 text-xs font-medium rounded', vimMode ? 'bg-emerald-600/30 text-emerald-300 hover:bg-emerald-600/50' : 'bg-white/10 hover:bg-white/20 text-slate-200')} title="Toggle VIM keybindings">
                        Vim
                      </button>
                      <button onClick={validateFile} className="px-2.5 py-1.5 text-xs font-medium rounded bg-white/10 hover:bg-white/20 text-slate-200" title="Validate / lint file">
                        Validate
                      </button>
                      {Boolean(active.path.endsWith('.yaml') || active.path.endsWith('.yml')) && (
                        <>
                          <button
                            type="button"
                            onClick={() => void testEsphomeConfig()}
                            className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded bg-emerald-600/30 text-emerald-300 hover:bg-emerald-600/50"
                            title="Test & validate ESPHome YAML config"
                            data-testid="ws-esphome-validate-btn"
                          >
                            <CheckCircle2 size={13} /> Test ESPHome
                          </button>
                          <button
                            type="button"
                            onClick={() => askJarvisEsphome()}
                            className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded bg-fuchsia-600/30 text-fuchsia-300 hover:bg-fuchsia-600/50"
                            title="Ask Jarvis to review or edit this ESPHome config"
                            data-testid="ws-esphome-ask-btn"
                          >
                            <MessageSquare size={13} /> Ask Jarvis
                          </button>
                        </>
                      )}
                      {isAdmin && (
                        <button
                          type="button"
                          onClick={() => {
                            if (active.path.endsWith('.bin')) setFlashPath(active.path);
                            setShowFlashModal(true);
                          }}
                          className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded bg-amber-600/30 text-amber-300 hover:bg-amber-600/50"
                          title="Flash firmware to ESPHome device via OTA (Admin only)"
                          data-testid="ws-esphome-flash-btn"
                        >
                          <Zap size={13} /> Flash Device
                        </button>
                      )}
                      <button onClick={gitDiffView} disabled={gitBusy || !gitEnabled} className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded bg-white/10 hover:bg-white/20 text-slate-200 disabled:opacity-40" title="View diff in editor">
                        <GitPullRequest size={13} /> Diff
                      </button>
                      <button onClick={() => void downloadFile()} disabled={!active} className="p-1.5 text-slate-400 hover:text-white hover:bg-white/10 rounded disabled:opacity-30" title="Download">
                        <Download size={15} />
                      </button>
                      <button onClick={() => void saveFile()} disabled={!active.dirty || !canSaveActive || saving} className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-40" title="Save (Ctrl+S)">
                        {saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
                        Save
                      </button>
                    </div>
                  </div>
                  <div className="flex-1 min-h-0 flex flex-col">
                    <div className="flex-1 min-h-0">
                      <CodeEditor
                        key={active.path}
                        value={active.content}
                        onChange={onEditorChange}
                        language={language as never}
                        vim={vimMode}
                        readOnly={active.truncated}
                        height="100%"
                      />
                    </div>
                    {problems.open && (
                      <div className="shrink-0 h-44 border-t border-white/10 bg-[#0b0f1a] flex flex-col">
                        <div className="flex items-center justify-between px-3 py-1 border-b border-white/5">
                          <span className="text-xs uppercase tracking-wide text-slate-400">
                            Problems {problems.count > 0 ? `(${problems.count})` : ''}
                          </span>
                          <button onClick={() => setProblems((p) => ({ ...p, open: false }))} className="p-1 text-slate-500 hover:text-white rounded" title="Close">
                            <X size={12} />
                          </button>
                        </div>
                        <pre className="flex-1 overflow-auto custom-scrollbar text-xs font-mono text-slate-300 p-2 whitespace-pre-wrap">
                          {problems.text}
                        </pre>
                      </div>
                    )}
                  </div>
                </>
              )}
            </>
          ) : (
            <div className="flex flex-col items-center justify-center h-full px-6 text-center gap-4" data-testid="ws-empty-launchpad">
              <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-indigo-500/25 bg-indigo-500/10 text-indigo-300">
                <MessageSquare size={26} />
              </div>
              <div className="space-y-1 max-w-md">
                <h3 className="text-base font-semibold text-white">{workspace.display_name}</h3>
                <p className="text-xs sm:text-sm text-slate-400">
                  Start a focused Jarvis chat, browse files, or open a terminal in this workspace.
                </p>
              </div>
              <div className="flex flex-wrap items-center justify-center gap-2">
                {mode.main ? (
                  <button
                    type="button"
                    onClick={openMain}
                    className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 transition-colors"
                  >
                    <mode.main.icon size={15} /> {mode.main.label}
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => void focusChatView()}
                  data-testid="ws-empty-start-chat"
                  className={cn(
                    'inline-flex min-h-11 items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold transition-colors',
                    mode.main ? 'border border-white/10 bg-white/5 text-slate-200 hover:bg-white/10' : 'bg-indigo-600 text-white hover:bg-indigo-500',
                  )}
                >
                  <MessageSquare size={15} /> Open Chat Interface
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setLayoutMode('ide');
                    setActiveView('explorer');
                    if (isTablet) setTabletDrawerOpen(true);
                    if (isPhone) setMobilePane('panel');
                  }}
                  className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-white/10 transition-colors"
                >
                  <FolderOpen size={15} /> Browse Files
                </button>
                <button
                  type="button"
                  onClick={() => setShowSecrets(true)}
                  className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-xs font-medium text-slate-300 hover:bg-white/10 transition-colors"
                >
                  <KeyRound size={14} /> {workspacePrivacy === 'dev' ? 'Dev / Curator' : 'Private / Local'}
                </button>
              </div>
            </div>
          )}
          {/* Documents stay open behind the other tabs, so nothing typed in them is lost by looking elsewhere. */}
          {tabs.filter(isDocument).map((tab) => {
            const key = tab.documentKey ?? 0;
            const shown = !showDiff && active?.path === tab.path;
            return (
              <div key={key} className={shown ? 'min-h-0 flex-1' : 'hidden'}>
                <OfficeEditor
                  ref={(editor) => {
                    if (editor) documentEditorsRef.current.set(key, editor);
                    else documentEditorsRef.current.delete(key);
                  }}
                  url={tab.blobUrl ?? ''}
                  format={tab.kind === 'docx' ? 'docx' : 'odf'}
                  workspaceId={workspace.id}
                  path={tab.path}
                  shown={shown}
                  onDirtyChange={(dirty) => documentChanged(key, dirty)}
                  onSaved={(file) => documentSaved(key, file)}
                />
              </div>
            );
          })}
          {/* Chat tabs stay mounted while hidden, so a running turn keeps going
              when another tab (or the diff) is in front of it. */}
          {tabs
            .filter((t) => t.kind === 'chat')
            .map((t) => {
              const chatId = t.path.slice('chat:'.length);
              return (
                <div key={t.path} className={cn('flex-1 min-h-0 flex-col', !showDiff && activeTab === t.path ? 'flex' : 'hidden')}>
                  <WorkspaceChatTab
                    workspaceId={workspace.id}
                    workspaceName={workspace.display_name}
                    workspacePrivacy={workspacePrivacy}
                    chatId={chatId}
                    initial={pendingChatMessages[chatId] ?? null}
                    onInitialSent={() =>
                      setPendingChatMessages((prev) => Object.fromEntries(Object.entries(prev).filter(([id]) => id !== chatId)))
                    }
                    onTitle={(title) => setChatTitle(chatId, title)}
                    onRunningChange={(running) => setChatRunning(chatId, running)}
                    onOpenSecrets={() => setShowSecrets(true)}
                    availableModels={integrations?.alpaca.models ?? []}
                    selectedModel={selectedModel}
                    onSelectModel={setSelectedModel}
                  />
                </div>
              );
            })}
          </div>
          {terminalOpen && terminalPosition === 'bottom' && mobilePane !== 'terminal' && (
            <div
              style={{ height: `${terminalHeight}px` }}
              className="hidden md:flex shrink-0 border-t border-white/10 bg-[#0b0f1a] flex-col relative"
            >
              {/* Drag resize handle */}
              <div
                onMouseDown={startResize}
                className="absolute top-0 left-0 right-0 h-1 cursor-ns-resize hover:bg-indigo-500/50 transition-colors z-20"
              />
              
              {/* Header bar */}
              <div className="flex items-center justify-between px-3 py-1.5 border-b border-white/5 bg-[#0d1222]">
                <span className="text-xs uppercase tracking-wide text-slate-400 font-semibold">
                  Terminal
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => {
                      setTerminalPosition('sidebar');
                      setTerminalOpen(false);
                      setActiveView('terminal');
                    }}
                    className="p-1 text-slate-400 hover:text-white rounded transition-colors"
                    title="Move Panel to Sidebar"
                  >
                    <ChevronRight size={13} />
                  </button>
                  <button
                    onClick={() => setTerminalOpen(false)}
                    className="p-1 text-slate-400 hover:text-white rounded transition-colors"
                    title="Close Terminal"
                  >
                    <X size={13} />
                  </button>
                </div>
              </div>
              
              {/* Terminal content */}
              <div className="flex-1 min-h-0">
                <TerminalPane workspace={workspace} />
              </div>
            </div>
          )}
        </div>

        {/* Full-width terminal pane for phones. */}
        {mobilePane === 'terminal' && (
          <div className="md:hidden flex-1 min-w-0 min-h-0 flex flex-col bg-[#0b0f1a]">
            <div className="flex items-center justify-between px-3 py-1.5 min-h-11 border-b border-white/5 bg-[#0d1222]">
              <span className="text-xs uppercase tracking-wide text-slate-400 font-semibold">Terminal</span>
            </div>
            <div className="flex-1 min-h-0">
              <TerminalPane workspace={workspace} />
            </div>
          </div>
        )}
      </div>

      {/* Phone navigation: every view is one tap away. Tabs use role="tab"
          so they cannot be mistaken for the activity rail's buttons. */}
      {!keyboardOpen && (
      <nav
        role="tablist"
        aria-label="Workspace views"
        className="md:hidden shrink-0 border-t border-white/10 bg-[#0d1222] flex flex-wrap items-stretch safe-area-bottom"
      >
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === 'panel' && activeView === 'explorer'}
          onClick={() => {
            setActiveView('explorer');
            setMobilePane('panel');
          }}
          className={cn(
            'relative min-w-11 flex-auto min-h-12 flex flex-col items-center justify-center gap-0.5 py-1.5 px-0.5 text-xs leading-tight font-semibold transition-colors',
            mobilePane === 'panel' && activeView === 'explorer' ? 'text-white bg-white/10' : 'text-slate-400',
          )}
        >
          <FolderOpen size={18} />
          <span className="whitespace-normal break-words text-center leading-tight">Files</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === 'panel' && activeView === 'artifacts'}
          onClick={() => {
            setActiveView('artifacts');
            setMobilePane('panel');
          }}
          className={cn(
            'relative min-w-11 flex-auto min-h-12 flex flex-col items-center justify-center gap-0.5 py-1.5 px-0.5 text-xs leading-tight font-semibold transition-colors',
            mobilePane === 'panel' && activeView === 'artifacts' ? 'text-white bg-white/10' : 'text-slate-400',
          )}
        >
          <Package size={18} />
          <span className="whitespace-normal break-words text-center leading-tight">Artifacts</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === 'editor' && active?.kind !== 'chat'}
          aria-label="Editor"
          onClick={() => setMobilePane('editor')}
          className={cn(
            'relative min-w-11 flex-auto min-h-12 flex flex-col items-center justify-center gap-0.5 py-1.5 px-0.5 text-xs leading-tight font-semibold transition-colors',
            mobilePane === 'editor' && active?.kind !== 'chat' ? 'text-white bg-white/10' : 'text-slate-400',
          )}
        >
          <Code2 size={18} />
          {/* The name of the file stands above it; a long one here pushed the other buttons off the screen. */}
          <span className="whitespace-normal break-words text-center leading-tight">Editor</span>
          {tabs.length > 0 && (
            <span
              aria-hidden="true"
              className="absolute top-1 right-1 min-w-4 h-4 px-1 rounded-full bg-indigo-500 text-white text-xs leading-tight font-bold flex items-center justify-center"
            >
              {tabs.length}
            </span>
          )}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={
            (mobilePane === 'editor' && active?.kind === 'chat') ||
            (mobilePane === 'panel' && activeView === 'chat')
          }
          aria-label="Chat"
          onClick={() => {
            if (active?.kind === 'chat') {
              setMobilePane('editor');
            } else {
              setActiveView('chat');
              setMobilePane('panel');
            }
          }}
          className={cn(
            'relative min-w-11 flex-auto min-h-12 flex flex-col items-center justify-center gap-0.5 py-1.5 px-0.5 text-xs leading-tight font-semibold transition-colors',
            (mobilePane === 'editor' && active?.kind === 'chat') ||
              (mobilePane === 'panel' && activeView === 'chat')
              ? 'text-white bg-white/10'
              : 'text-slate-400',
          )}
        >
          <MessageSquare size={18} />
          <span className="whitespace-normal break-words text-center leading-tight">Chat</span>
        </button>
        {barAction ? (
          <button
            type="button"
            aria-label={barAction.label}
            onClick={openMain}
            className="relative flex min-h-12 min-w-0 flex-1 flex-col items-center justify-center gap-0.5 bg-indigo-600/25 py-1.5 px-0.5 text-xs leading-tight font-semibold text-indigo-100 transition-colors"
          >
            <barAction.icon size={18} />
            <span className="whitespace-normal break-words text-center leading-tight">{barAction.short}</span>
          </button>
        ) : (
          <button
            type="button"
            role="tab"
            aria-selected={mobilePane === 'panel' && activeView === 'git'}
            onClick={() => {
              setActiveView('git');
              setMobilePane('panel');
            }}
            className={cn(
              'relative min-w-11 flex-auto min-h-12 flex flex-col items-center justify-center gap-0.5 py-1.5 px-0.5 text-xs leading-tight font-semibold transition-colors',
              mobilePane === 'panel' && activeView === 'git' ? 'text-white bg-white/10' : 'text-slate-400',
            )}
          >
            <GitBranch size={18} />
            <span className="whitespace-normal break-words text-center leading-tight">Git</span>
          </button>
        )}
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === 'terminal'}
          onClick={() => setMobilePane('terminal')}
          className={cn(
            'relative min-w-11 flex-auto min-h-12 flex flex-col items-center justify-center gap-0.5 py-1.5 px-0.5 text-xs leading-tight font-semibold transition-colors',
            mobilePane === 'terminal' ? 'text-white bg-white/10' : 'text-slate-400',
          )}
        >
          <Terminal size={18} />
          <span className="whitespace-normal break-words text-center leading-tight">Terminal</span>
        </button>
      </nav>
      )}

      {/* Status bar */}
      <div className="hidden md:flex min-h-7 shrink-0 bg-[#0d1222] border-t border-white/10 flex-wrap items-center gap-x-4 gap-y-1 px-3 py-1 text-xs text-slate-400">
        <span className="flex items-center gap-1">
          <GitBranch size={12} />
          {gitEnabled ? (
            <select
              value={gitStatus?.branch ?? ''}
              onChange={(e) => {
                const v = e.target.value;
                if (v === '__new__') {
                  void askText({ title: 'New branch', label: 'Name', confirmLabel: 'Create' }).then((name) => {
                    if (name) void switchBranch(name, true);
                  });
                } else if (v) {
                  void switchBranch(v);
                }
              }}
              disabled={branchBusy || (branches.length === 0 && !gitStatus?.branch)}
              className="bg-transparent text-xs text-slate-200 outline-none cursor-pointer disabled:opacity-50 max-w-[140px]"
              title="Switch branch"
            >
              {(branches.length ? branches : gitStatus?.branch ? [gitStatus.branch] : []).map((b) => (
                <option key={b} value={b} className="bg-[#0d1222] text-slate-200">{b}</option>
              ))}
              <option value="__new__" className="bg-[#0d1222] text-slate-200">+ New branch...</option>
            </select>
          ) : (
            'no git repo'
          )}
        </span>
        <span className="break-words min-w-0">{activeTab ? `📄 ${activeTab}` : 'No file open'}</span>
        {tabs.length > 1 && <span className="text-slate-600">{tabs.length} open</span>}
        <span className="ml-auto">{workspace.display_name}</span>
      </div>

      <ModePicker open={pickingMode} mode={mode.id} onClose={() => setPickingMode(false)} onChoose={(next) => void chooseMode(next)} />
      {musicOpen ? (
        <Suspense fallback={null}>
          <MusicStudio workspaceId={workspace.id} onClose={() => setMusicOpen(false)} />
        </Suspense>
      ) : null}

      <BottomSheet
        open={phoneSheet === 'workspace'}
        onClose={() => setPhoneSheet(null)}
        title={workspace.display_name}
        testId="ws-more-sheet"
      >
        <div className="py-1 text-sm">
          {[
            { label: `Mode: ${mode.label}`, hint: 'What this workspace is for', icon: mode.icon, open: () => setPickingMode(true) },
            // A mode that is only guessed leaves Git in the bar, so what it is for stands here.
            ...(!barAction && mode.main ? [{ label: mode.main.label, hint: 'What this mode is for', icon: mode.main.icon, open: undefined }] : []),
            ...(barAction ? [{ label: 'Git', hint: 'Changes, branches and history', icon: GitBranch, open: () => openPanel('git') }] : []),
            { label: 'Tools', hint: 'Music, pictures, 3D, games, checks', icon: Wrench, open: () => openPanel('tools') },
            { label: 'Alpaca & Hub', hint: 'Which model answers, and Curator', icon: Cpu, open: () => openPanel('integrations') },
            { label: 'Secrets & Environment', hint: 'Keys, and private or dev', icon: KeyRound, open: () => setShowSecrets(true) },
          ].map(({ label, hint, icon: Icon, open }) => (
            <button
              key={label}
              type="button"
              onClick={() => {
                setPhoneSheet(null);
                if (open) open();
                else openMain();
              }}
              className="flex min-h-14 w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-slate-200 hover:bg-white/10"
            >
              <Icon size={18} className="shrink-0 text-indigo-300" />
              <span className="min-w-0">
                <span className="block font-medium">{label}</span>
                <span className="block text-xs text-slate-400">{hint}</span>
              </span>
            </button>
          ))}
        </div>
      </BottomSheet>

      <BottomSheet
        open={phoneSheet === 'folder'}
        onClose={() => setPhoneSheet(null)}
        title="New or upload"
        testId="ws-folder-actions-sheet"
      >
        <div className="py-1 text-sm">{renderFolderActions(() => setPhoneSheet(null), true)}</div>
      </BottomSheet>

      <BottomSheet
        open={phoneSheet === 'row' && sheetEntry !== null}
        onClose={() => {
          setPhoneSheet(null);
          setSheetEntry(null);
        }}
        title={sheetEntry?.name ?? 'File actions'}
        testId="ws-row-actions-sheet"
      >
        <div className="py-1 text-sm">
          {sheetEntry ? renderEntryActions(sheetEntry, () => setPhoneSheet(null), true) : null}
        </div>
      </BottomSheet>

      <BottomSheet
        open={phoneSheet === 'editor'}
        onClose={() => setPhoneSheet(null)}
        title="File actions"
        testId="ws-editor-actions-sheet"
      >
        <div className="py-1 text-sm">{renderEditorActions(() => setPhoneSheet(null), true)}</div>
      </BottomSheet>

      {ctxMenu && (
        <>
          <div
            className="fixed inset-0 z-40"
            onClick={closeCtxMenu}
            onContextMenu={(e) => {
              e.preventDefault();
              closeCtxMenu();
            }}
          />
          <div
            className="fixed z-50 min-w-[190px] rounded-md border border-white/10 bg-[#0d1222] shadow-xl py-1 text-sm"
            style={{
              top: Math.min(ctxMenu.y, window.innerHeight - 230),
              left: Math.min(ctxMenu.x, window.innerWidth - 210),
            }}
            onClick={(e) => e.stopPropagation()}
          >
            {ctxMenu.entry
              ? renderEntryActions(ctxMenu.entry, closeCtxMenu)
              : renderFolderActions(closeCtxMenu)}
          </div>
        </>
      )}

      {showFlashModal && isAdmin && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
          <div className="w-full max-w-md rounded-2xl border border-white/10 bg-[#0d1322] p-5 shadow-2xl text-slate-100 space-y-4">
            <div className="flex items-center justify-between border-b border-white/10 pb-3">
              <div className="flex items-center gap-2">
                <Zap size={18} className="text-amber-400" />
                <h3 className="text-sm font-semibold text-white">Flash ESPHome Device (OTA)</h3>
              </div>
              <button
                type="button"
                onClick={() => setShowFlashModal(false)}
                className="rounded p-1 text-slate-400 hover:bg-white/10 hover:text-white"
              >
                <X size={16} />
              </button>
            </div>

            <div className="space-y-3 text-xs">
              <div>
                <label htmlFor="ws-flash-device-select" className="block text-slate-400 mb-1">Target ESPHome Device</label>
                <select
                  id="ws-flash-device-select"
                  value={flashDevice}
                  onChange={(e) => setFlashDevice(e.target.value)}
                  className="w-full glass-input bg-black/40 px-3 py-2 text-xs text-slate-200"
                  data-testid="ws-flash-device-select"
                >
                  <option value="">Select an ESPHome device...</option>
                  {(esphomeDevs ?? []).map((d) => (
                    <option key={d.name} value={d.name}>
                      {d.friendly_name || d.name} ({d.host}:{d.port || 6053})
                    </option>
                  ))}
                </select>
                {(esphomeDevs ?? []).length === 0 && (
                  <p className="mt-1 text-xs text-slate-500">
                    No ESPHome devices found in settings. Add one in Admin &gt; Hardware or pair one.
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="ws-flash-path-input" className="block text-slate-400 mb-1">Firmware binary path in workspace (.bin)</label>
                <input
                  id="ws-flash-path-input"
                  type="text"
                  value={flashPath}
                  onChange={(e) => setFlashPath(e.target.value)}
                  placeholder="e.g. .esphome/build/smart-speaker/build/smart-speaker.bin"
                  className="w-full glass-input bg-black/40 px-3 py-2 text-xs text-slate-200 font-mono"
                  data-testid="ws-flash-path-input"
                />
              </div>

              <div>
                <label htmlFor="ws-flash-password-input" className="block text-slate-400 mb-1">OTA Password (optional)</label>
                <PasswordField
                  id="ws-flash-password-input"
                  value={flashPassword}
                  onChange={(e) => setFlashPassword(e.target.value)}
                  placeholder="Leave blank if no OTA password"
                  className="w-full min-h-11 glass-input bg-black/40 px-3 py-2 text-xs text-slate-200"
                  data-testid="ws-flash-password-input"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 border-t border-white/10 pt-3">
              <button
                type="button"
                disabled={flashing}
                onClick={() => setShowFlashModal(false)}
                className="px-3 py-1.5 text-xs text-slate-400 hover:text-white"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={flashing || !flashDevice || !flashPath}
                onClick={() => void runFlashEsphome()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-500 disabled:opacity-40"
                data-testid="ws-flash-confirm-btn"
              >
                {flashing ? <Loader2 size={13} className="animate-spin" /> : <Zap size={13} />}
                {flashing ? 'Flashing...' : 'Flash Firmware (OTA)'}
              </button>
            </div>
          </div>
        </div>
      )}
      <PullNotesModal
        open={pullNotesOpen}
        onClose={() => setPullNotesOpen(false)}
        workspaceId={workspace.id}
        onImported={() => {
          void loadDir(currentPath);
        }}
      />
      <ImportFromNextcloudModal
        open={importNextcloudOpen}
        onClose={() => setImportNextcloudOpen(false)}
        workspaceId={workspace.id}
        onImported={() => {
          void loadDir(currentPath);
        }}
      />
      <SendToNextcloudModal
        open={Boolean(sendToNextcloudPath)}
        onClose={() => setSendToNextcloudPath(null)}
        workspaceId={workspace.id}
        workspacePath={sendToNextcloudPath ?? ''}
        onSent={() => {
          void refreshOrigins();
        }}
      />
    </div>
  );
}
