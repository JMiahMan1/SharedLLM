/**
 * What a chat looks like. Tailwind classes, never colour values: the app's
 * themes recolour classes (src/themes/theme-remap.css), and an inline colour
 * would stay dark on a light theme.
 */
export interface ConversationLook {
  bubble: { own: string; theirs: string };
  /** The line that says which message this one answers. */
  quote: { own: string; theirs: string };
  linkCard: { own: string; theirs: string };
  /** A bubble that is open or picked. */
  ring: string;
  day: string;
  effectPicker: string;
  effectOption: string;
}

const SHARED = {
  linkCard: { own: 'bg-black/20', theirs: 'border border-white/10 bg-black/25' },
  day: 'bg-white/5 text-slate-400',
} as const;

export const FAMILY_LOOK: ConversationLook = {
  ...SHARED,
  bubble: {
    own: 'bg-gradient-to-br from-purple-600 to-indigo-600 text-white shadow-md shadow-purple-900/30',
    theirs: 'border border-white/[0.06] bg-slate-800/90 text-slate-100 shadow-sm',
  },
  quote: { own: 'border-white/60 bg-black/15 text-white/80', theirs: 'border-purple-400 bg-black/20 text-slate-300' },
  ring: 'ring-2 ring-purple-400/50',
  effectPicker: 'border-white/10 bg-slate-900',
  effectOption: 'text-slate-100 hover:bg-white/10',
};

export const PRIVATE_LOOK: ConversationLook = {
  ...SHARED,
  bubble: {
    own: 'bg-gradient-to-br from-rose-600 to-purple-600 text-white',
    theirs: 'border border-white/[0.06] bg-slate-800/90 text-slate-100',
  },
  quote: { own: 'border-white/60 bg-black/15 text-white/80', theirs: 'border-rose-300 bg-black/20 text-slate-300' },
  ring: 'ring-2 ring-rose-300/70',
  effectPicker: 'border-rose-300/30 bg-slate-900',
  effectOption: 'text-slate-100 hover:bg-rose-500/20',
};
