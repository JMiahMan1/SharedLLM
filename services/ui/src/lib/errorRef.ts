/**
 * A short reference to quote when reporting a failure ("profile-3f9k2a").
 *
 * The same failure gets the same reference every time it is shown, so a
 * person can match a screenshot to the report it belongs to, and retry keeps
 * it stable when the error has not changed.
 */

/** Stable, deterministic reference for an error (message plus, when we have one, its status). */
export function errorReference(error?: unknown): string {
  const name = error instanceof Error ? error.name : '';
  const message = error instanceof Error ? error.message : String(error ?? 'unknown');
  const status =
    typeof error === 'object' && error !== null && 'response' in error
      ? String((error as { response?: { status?: unknown } }).response?.status ?? '')
      : '';
  const seed = `${name}|${status}|${message}`;
  // djb2: small, stable, and good enough to tell two different errors apart.
  let h = 5381;
  for (let i = 0; i < seed.length; i++) h = ((h << 5) + h + seed.charCodeAt(i)) | 0;
  return `ref-${(h >>> 0).toString(36).padStart(6, '0').slice(-6)}`;
}

/** Copy a reference to the clipboard, if the browser lets us. */
export async function copyReference(reference: string): Promise<boolean> {
  try {
    await navigator.clipboard?.writeText(reference);
    return true;
  } catch {
    return false;
  }
}