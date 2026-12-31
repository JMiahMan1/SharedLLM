import { Code2, FilePlus2, FileText, Gamepad2, Image, LayoutGrid, Music, Presentation, type LucideIcon } from 'lucide-react';
import type { WorkspaceMode } from '../types/api';

/** The part of the Tools panel a mode puts first. */
export type StudioPart = 'pictures' | 'slides' | 'games';

export interface WorkspaceModeInfo {
  id: WorkspaceMode;
  label: string;
  hint: string;
  icon: LucideIcon;
  /** The one thing this mode is for: a button of its own, next to the usual places. */
  main?: { label: string; short: string; icon: LucideIcon };
  /** The part of the Tools panel that comes first. */
  part?: StudioPart;
  /** Questions that make sense with nothing but the files here. */
  asks: string[];
}

export const WORKSPACE_MODES: WorkspaceModeInfo[] = [
  { id: 'everything', label: 'Everything', hint: 'All tools side by side', icon: LayoutGrid, asks: [] },
  {
    id: 'music', label: 'Music', hint: 'Songs, sheet music, podcasts and the mixing desk', icon: Music,
    main: { label: 'Music studio', short: 'Studio', icon: Music },
    asks: ['Which songs are here, and what are they about?', 'Suggest a new verse for the song here'],
  },
  {
    id: 'writing', label: 'Writing', hint: 'Letters, notes and documents', icon: FileText,
    main: { label: 'New document', short: 'New', icon: FilePlus2 },
    asks: ['Summarise the documents here', 'What is still unfinished in the documents here?'],
  },
  {
    id: 'code', label: 'Code', hint: 'Editor, Git and the terminal', icon: Code2,
    asks: ['Explain how this project is put together', 'Review my latest changes'],
  },
  {
    id: 'pictures', label: 'Pictures', hint: 'Make and change pictures', icon: Image, part: 'pictures',
    main: { label: 'Make a picture', short: 'Picture', icon: Image },
    asks: ['Which pictures are here?', 'Suggest five pictures that would fit in here'],
  },
  {
    id: 'slides', label: 'Slides', hint: 'Turn text into slides', icon: Presentation, part: 'slides',
    main: { label: 'Make slides', short: 'Slides', icon: Presentation },
    asks: ['Suggest an outline for slides from the notes here', 'Summarise the slides here'],
  },
  {
    id: 'games', label: 'Games', hint: 'Build a small game and try it', icon: Gamepad2, part: 'games',
    main: { label: 'New game', short: 'Game', icon: Gamepad2 },
    asks: ['Suggest three improvements for the game here', 'Explain how the game here works'],
  },
  {
    id: 'social', label: 'Social', hint: 'Generate and post images, text-on-background cards, devotionals, and videos', icon: Presentation,
    main: { label: 'Social creator', short: 'Create', icon: Presentation },
    part: 'pictures',
    asks: ['What topic or message should the post cover?', 'Which platform and format (image, card, devotional, video)?'],
  },
];

export function modeInfo(id: string | null | undefined): WorkspaceModeInfo {
  return WORKSPACE_MODES.find((mode) => mode.id === id) ?? WORKSPACE_MODES[0];
}

const KINDS: [WorkspaceMode, RegExp][] = [
  ['music', /\.(mp3|wav|ogg|m4a|flac|mid|midi|musicxml)$/i],
  ['slides', /\.(pptx|odp)$/i],
  ['pictures', /\.(png|jpe?g|webp|gif|heic)$/i],
  ['code', /\.(py|tsx?|jsx?|go|rs|java|c|cpp|h|sh|sql)$/i],
  ['writing', /\.(docx|odt|md|txt|pdf)$/i],
  ['games', /\.(html|js|css|gltf|obj|fbx|svg)$/i],
];

/**
 * What a workspace nobody has chosen a mode for looks like it is used for.
 * One kind has to make up at least half of the files that say anything, so a
 * mixed workspace keeps everything side by side.
 */
export function suggestMode(paths: string[]): WorkspaceMode {
  const kinds = paths.flatMap((path) => KINDS.find(([, pattern]) => pattern.test(path))?.[0] ?? []);
  for (const [mode] of KINDS) {
    if (kinds.filter((kind) => kind === mode).length * 2 >= Math.max(kinds.length, 1)) return mode;
  }
  return 'everything';
}
