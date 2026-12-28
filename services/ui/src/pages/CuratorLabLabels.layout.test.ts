import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const root = resolve(__dirname, '../..');

function read(rel: string): string {
  return readFileSync(resolve(root, rel), 'utf8');
}

describe('Curator/Lab/Automations label layout (e2e-safe contract)', () => {
  const lab = read('src/pages/JarvisLab.tsx');
  const curator = read('src/pages/Curator.tsx');
  const ttc = read('src/components/settings/TeacherTracesCard.tsx');

  it('keeps mission textarea at rows={4} for 320px/130% hint-fit (literal rows={3} fails ui-browser gate)', () => {
    expect(lab).toContain('rows={4}');
    expect(lab).toContain('className="glass-input flex-1 resize-none text-base"');
  });

  it('keeps TeacherTracesCard Stat padding p-2 sm:p-3 with tracking-widest to avoid mid-word break at 320px/130%', () => {
    expect(ttc).toContain('min-w-0 rounded-xl border border-white/10 bg-black/20 p-2 sm:p-3');
    expect(ttc).toContain('min-w-0 break-words text-xs font-black uppercase tracking-widest text-slate-500');
  });

  it('keeps min-h-11 on Curator controls for 44px tap targets (removing them fails ui-browser gate)', () => {
    for (const token of [
      'inline-flex min-h-11 items-center px-3 py-2 rounded-xl bg-white/5 border border-white/10 text-sm text-slate-200 hover:bg-white/10">Back to Admin</Link>',
      'inline-flex min-h-11 items-center gap-2 px-3 py-2 rounded-xl bg-white/5 border border-white/10 text-sm text-slate-200 hover:bg-white/10',
      'inline-flex min-h-11 items-center gap-2 px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-sm disabled:opacity-50',
      'inline-flex min-h-11 items-center gap-2 text-sm text-indigo-300 hover:text-indigo-200',
      'inline-flex min-h-11 items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 font-bold text-sm disabled:opacity-50',
      'inline-flex min-h-11 items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-white/5 border border-white/10 text-slate-200 font-bold text-sm disabled:opacity-50',
    ]) {
      expect(curator).toContain(token);
    }
    // Job ID input also keeps min-h-11
    expect(curator).toContain('className="min-h-11 flex-1 bg-black/20 border border-white/10 rounded-xl px-3 py-2.5 text-base text-white placeholder:text-slate-600"');
  });

  it('keeps search input pr-3 for placeholder fit (removing it fails ui-browser gate)', () => {
    expect(lab).toContain('className="glass-input w-full min-h-11 text-base pl-9 pr-3 sm:w-64"');
  });

  it('keeps missions grid directly under Missions heading with no pb-20 wrapper', () => {
    expect(lab).not.toContain('pb-20');
    expect(lab).toContain('className="grid grid-cols-1 lg:grid lg:grid-cols-2 lg:gap-4"');
  });

  it('keeps 5 mission controls at text-xs (no sm:text-[10px]) so text stays >=12px', () => {
    expect(lab).not.toContain('sm:text-[10px]');
    expect(lab).toContain("const actionBtn = 'glass-button min-h-11 px-3 flex items-center gap-1 text-xs font-black uppercase tracking-widest disabled:opacity-50';");
  });
});
