/**
 * Line diff used to show the reviewer their own changes before saving
 * ("the page shows the person's own diff before saving"). Trims the common
 * prefix/suffix, then runs an LCS on the middle. Very large middles fall back
 * to marking the whole middle as changed so the preview stays responsive.
 */

export interface DiffRow {
  type: 'context' | 'add' | 'del';
  /** 1-based line number in the original file, null for added rows. */
  old: number | null;
  /** 1-based line number in the new file, null for deleted rows. */
  new: number | null;
  text: string;
}

export function computeLineDiff(oldText: string, newText: string): DiffRow[] {
  const oldLines = oldText.split('\n');
  const newLines = newText.split('\n');
  const rows: DiffRow[] = [];

  let prefix = 0;
  while (prefix < oldLines.length && prefix < newLines.length && oldLines[prefix] === newLines[prefix]) {
    rows.push({ type: 'context', old: prefix + 1, new: prefix + 1, text: oldLines[prefix] });
    prefix += 1;
  }

  let oldSuffix = oldLines.length;
  let newSuffix = newLines.length;
  while (oldSuffix > prefix && newSuffix > prefix && oldLines[oldSuffix - 1] === newLines[newSuffix - 1]) {
    oldSuffix -= 1;
    newSuffix -= 1;
  }

  const oldMid = oldLines.slice(prefix, oldSuffix);
  const newMid = newLines.slice(prefix, newSuffix);

  if (oldMid.length === 0 && newMid.length === 0) {
    // nothing between the prefix and suffix
  } else if (oldMid.length * newMid.length > 4_000_000) {
    // Too large for the LCS table: show the middle as one delete + one add.
    for (let i = 0; i < oldMid.length; i += 1) {
      rows.push({ type: 'del', old: prefix + i + 1, new: null, text: oldMid[i] });
    }
    for (let j = 0; j < newMid.length; j += 1) {
      rows.push({ type: 'add', old: null, new: prefix + j + 1, text: newMid[j] });
    }
  } else {
    // Classic LCS dynamic programming over the changed middle.
    const m = oldMid.length;
    const n = newMid.length;
    const table: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0));
    for (let i = m - 1; i >= 0; i -= 1) {
      for (let j = n - 1; j >= 0; j -= 1) {
        table[i][j] = oldMid[i] === newMid[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < m && j < n) {
      if (oldMid[i] === newMid[j]) {
        rows.push({ type: 'context', old: prefix + i + 1, new: prefix + j + 1, text: oldMid[i] });
        i += 1;
        j += 1;
      } else if (table[i + 1][j] >= table[i][j + 1]) {
        rows.push({ type: 'del', old: prefix + i + 1, new: null, text: oldMid[i] });
        i += 1;
      } else {
        rows.push({ type: 'add', old: null, new: prefix + j + 1, text: newMid[j] });
        j += 1;
      }
    }
    while (i < m) {
      rows.push({ type: 'del', old: prefix + i + 1, new: null, text: oldMid[i] });
      i += 1;
    }
    while (j < n) {
      rows.push({ type: 'add', old: null, new: prefix + j + 1, text: newMid[j] });
      j += 1;
    }
  }

  // Common suffix: aligned at the end of both files, so the offset between
  // the two line numbers is constant.
  const suffixOffset = newLines.length - oldLines.length;
  for (let k = oldSuffix; k < oldLines.length; k += 1) {
    rows.push({ type: 'context', old: k + 1, new: k + suffixOffset + 1, text: oldLines[k] });
  }
  return rows;
}