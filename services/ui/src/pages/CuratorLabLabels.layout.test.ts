import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const root = resolve(__dirname, '../..');

function read(rel: string): string {
  return readFileSync(resolve(root, rel), 'utf8');
}

describe('Curator/Lab/Automations label layout (7dffc5f base contract)', () => {
  const lab = read('src/pages/JarvisLab.tsx');
  const curator = read('src/pages/Curator.tsx');

  it('keeps mission textarea at rows={3} with base class string', () => {
    expect(lab).toContain('rows={3}');
    expect(lab).not.toContain('rows={4}');
    expect(lab).not.toContain('rows={5}');
    expect(lab).toContain('className="glass-input flex-1 resize-none text-base"');
  });

  it('keeps mission search input at base class string (no pr-3)', () => {
    expect(lab).toContain('className="glass-input w-full min-h-11 text-base pl-9 sm:w-64"');
    expect(lab).not.toContain('pl-9 pr-3 sm:w-64');
  });

  it('keeps Curator controls at 7dffc5f base class strings', () => {
    // Back to Admin link: no inline-flex/items-center added, min-h-11 appended at end (base 7dffc5f)
    expect(curator).toContain('className="px-3 py-2 rounded-xl bg-white/5 border border-white/10 text-sm text-slate-200 hover:bg-white/10 min-h-11">Back to Admin</Link>');
    // Refresh
    expect(curator).toContain('className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-white/5 border border-white/10 text-sm text-slate-200 hover:bg-white/10 min-h-11"');
    // Send message
    expect(curator).toContain('className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl min-h-11 bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-sm disabled:opacity-50"');
    // Open Workspaces
    expect(curator).toContain('className="inline-flex items-center gap-2 text-sm text-indigo-300 hover:text-indigo-200 min-h-11"');
    // Load job
    expect(curator).toContain('className="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl min-h-11 bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 font-bold text-sm disabled:opacity-50"');
    // List jobs
    expect(curator).toContain('className="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl min-h-11 bg-white/5 border border-white/10 text-slate-200 font-bold text-sm disabled:opacity-50"');
    // Job ID input: base 7dffc5f string, text-base, no added min-h-11
    expect(curator).toContain('className="flex-1 bg-black/20 border border-white/10 rounded-xl px-3 py-2.5 text-base text-white placeholder:text-slate-600"');
    expect(curator).not.toContain('className="min-h-11 flex-1 bg-black/20 border border-white/10 rounded-xl px-3 py-2.5');
    expect(curator).not.toContain('className="flex-1 bg-black/20 border border-white/10 rounded-xl px-3 py-2.5 text-sm');
  });

  it('keeps no pb-20 or h-20 lg:hidden padding anywhere in JarvisLab', () => {
    expect(lab).not.toContain('pb-20');
    expect(lab).not.toContain('h-20 lg:hidden');
  });

  it('keeps missions grid at base class string', () => {
    expect(lab).toContain('className="grid grid-cols-1 lg:grid lg:grid-cols-2 lg:gap-4"');
  });

  it('keeps text-xs size floor on mission controls (no sub-12px text-[10px])', () => {
    expect(lab).not.toContain('sm:text-[10px]');
    expect(lab).not.toMatch(/text-\[1[01]px\]/);
  });
});
