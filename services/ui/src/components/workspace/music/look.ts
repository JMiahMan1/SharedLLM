/** How fields and buttons of the music studio look. */
export const box = 'glass-input min-h-11 w-full min-w-0 px-3 py-2 text-base';
export const main = 'flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50';
export const chip = (on: boolean) => `min-h-11 rounded-full border px-4 text-sm ${on ? 'border-indigo-400/60 bg-indigo-500/20 text-indigo-100' : 'border-white/10 text-slate-300 hover:bg-white/5'}`;
