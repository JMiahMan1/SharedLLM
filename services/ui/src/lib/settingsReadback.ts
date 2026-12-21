/**
 * What the hub read back from a setting change, and what it did not keep.
 *
 * The gateway answers a settings PATCH with the resource as the hub read it back, and names under
 * `not_kept` any setting the hub did not hold afterwards (an entry that restarted without the new
 * address, an Echo that kept other wake models). Callers pass that answer here so a change is only
 * reported as saved when the hub really kept it.
 */
import toast from 'react-hot-toast';

export interface ReadbackAnswer {
  not_kept?: unknown;
}

/** The setting keys the answer says the hub did not keep (empty when it kept them all). */
export function notKept(answer: ReadbackAnswer | null | undefined): string[] {
  const raw = answer?.not_kept;
  return Array.isArray(raw) ? raw.filter((k): k is string => typeof k === 'string') : [];
}

/**
 * Say plainly that a change did not stick, or say nothing when the hub kept it.
 * Returns the keys it did not keep, so the caller can decide whether to refetch.
 */
export function reportNotKept(answer: ReadbackAnswer | null | undefined, what = 'The hub did not keep'): string[] {
  const missing = notKept(answer);
  if (missing.length) toast.error(`${what} ${missing.join(', ')}.`);
  return missing;
}
