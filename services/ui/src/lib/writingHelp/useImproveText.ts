import { useEffect, useRef, useState, type RefObject } from 'react';

/** One changed stretch: positions in the text that was asked about. */
export interface TextChange {
  start: number;
  end: number;
  original: string;
  improved: string;
}

export interface Improvement {
  improved: string;
  marked: TextChange[];
  /** What was left as it is, and why. */
  notes?: string[];
}

interface Offer extends Improvement {
  /** The whole field when it was asked, and where in it the improved stretch begins and ends. */
  field: string;
  from: number;
  to: number;
  taken: TextChange[];
}

/** The text with only these changes made. */
export function withChanges(text: string, changes: TextChange[]): string {
  let out = '';
  let at = 0;
  for (const change of [...changes].sort((a, b) => a.start - b.start)) {
    out += text.slice(at, change.start) + change.improved;
    at = change.end;
  }
  return out + text.slice(at);
}

/** The field as it reads with what was taken so far. */
function fieldOf(offer: Offer, taken: TextChange[]): string {
  const asked = offer.field.slice(offer.from, offer.to);
  const text = taken.length === offer.marked.length ? offer.improved : withChanges(asked, taken);
  return offer.field.slice(0, offer.from) + (taken.length ? text : asked) + offer.field.slice(offer.to);
}

/**
 * "Improve my text" for a plain text field: asks for a better version of the selection (or of everything
 * up to `end`), and lets the person take all changes, single ones or none. Nothing changes by itself, and
 * what was typed since is never overwritten. `open` false (the writing window closed) forgets the offer.
 */
export function useImproveText(
  areaRef: RefObject<HTMLTextAreaElement | null>,
  field: string,
  setField: (next: string) => void,
  end: number,
  open: boolean,
  ask: (text: string) => Promise<Improvement>,
  errorText: (err: unknown) => string,
  /** The field as it is at this moment, where `field` can lag behind (a rich editor). */
  current?: () => string,
) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [offer, setOffer] = useState<Offer | null>(null);
  const [undo, setUndo] = useState<{ before: string; after: string } | null>(null);
  const round = useRef(0);

  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    setBusy(false); setError(null); setNotice(null); setOffer(null); setUndo(null);
  }
  // An answer still on its way belongs to the window that was closed.
  useEffect(() => { round.current += 1; }, [open]);

  const improveStretch = async (field: string, from: number, to: number) => {
    setError(null); setNotice(null); setOffer(null); setUndo(null);
    if (!field.slice(from, to).trim()) { setError('Write something first.'); return; }
    round.current += 1;
    const mine = round.current;
    setBusy(true);
    try {
      const answer = await ask(field.slice(from, to));
      if (mine !== round.current) return;
      if (answer.marked.length === 0) setNotice(answer.notes?.[0] ?? 'Your text already reads well.');
      else setOffer({ ...answer, field, from, to, taken: [] });
    } catch (err) {
      if (mine === round.current) setError(errorText(err));
    } finally {
      if (mine === round.current) setBusy(false);
    }
  };

  const improve = () => {
    const area = areaRef.current;
    const picked = area && area.selectionEnd > area.selectionStart && area.selectionEnd <= end;
    return improveStretch(field, picked ? area.selectionStart : 0, picked ? area.selectionEnd : end);
  };

  const take = (changes: TextChange[]) => {
    if (!offer) return;
    if ((current ? current() : field) !== fieldOf(offer, offer.taken)) {
      setError('The text was changed while improving. Press "Improve my text" again.');
      return;
    }
    const taken = [...offer.taken, ...changes];
    const after = fieldOf(offer, taken);
    setField(after);
    setUndo({ before: offer.field, after });
    setError(null);
    setNotice('Your text was improved.');
    setOffer(taken.length === offer.marked.length ? null : { ...offer, taken });
  };

  return {
    busy,
    error,
    notice: undo && field !== undo.after ? null : notice,
    improve,
    /** The same for this stretch of this text. */
    improveStretch,
    /** What is offered: the asked text and every change, taken or not. */
    offer: offer && { text: offer.field.slice(offer.from, offer.to), marked: offer.marked, taken: offer.taken, note: offer.notes?.[0] },
    take: (change: TextChange) => take([change]),
    takeAll: () => offer && take(offer.marked.filter((c) => !offer.taken.includes(c))),
    keepMine: () => { setOffer(null); setError(null); },
    /** Only offered until the person types again. */
    canUndo: Boolean(undo && field === undo.after),
    undo: () => {
      if (!undo || (current && current() !== undo.after)) return;
      setField(undo.before);
      setUndo(null); setOffer(null); setNotice(null);
    },
  };
}
