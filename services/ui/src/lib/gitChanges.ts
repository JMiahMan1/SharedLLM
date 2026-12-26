export type GitChange = 'New' | 'Changed' | 'Deleted' | 'Renamed' | 'Conflict';

/** `git status --porcelain` in words: which file, and what happened to it. */
export function changedFiles(lines: string[] | undefined): { path: string; what: GitChange }[] {
  return (lines ?? []).flatMap((line) => {
    if (line.length < 4 || line.startsWith('## ')) return [];
    const code = line.slice(0, 2);
    const path = (line.slice(3).split(' -> ').pop() ?? '').replace(/^"(.*)"$/, '$1');
    const what: GitChange = code.includes('U') || code === 'AA' || code === 'DD' ? 'Conflict'
      : code === '??' || code.includes('A') ? 'New'
      : code.includes('D') ? 'Deleted'
      : code.includes('R') || code.includes('C') ? 'Renamed' : 'Changed';
    return path ? [{ path, what }] : [];
  });
}
