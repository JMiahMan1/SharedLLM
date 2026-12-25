import { useCallback, useState } from 'react';

export interface MarkedChange {
  start: number;
  end: number;
  original: string;
  improved: string;
}

/** What the shared improve route answers. */
export interface ImproveTextAnswer {
  improved: string;
  marked: MarkedChange[];
  notes?: string[];
}

export interface ImproveResult {
  original: string;
  improved: string;
  marked: MarkedChange[];
  replaceStart: number;
  replaceEnd: number;
  /** Whole text at the moment the improve was asked, so a splice can never
   * land over words the person typed while the model was thinking. */
  snapshot: string;
}

export interface UseImproveTextOptions {
  /** Ask the shared improve route (mail or documents) about this text. */
  send: (text: string) => Promise<ImproveTextAnswer>;
  /** The current whole text of the composer or editor. */
  getText: () => string;
  /** Splice one range of the text; false when the change could not be made. */
  replace: (start: number, end: number, text: string) => boolean;
  /** Turn a failed request into one plain sentence. */
  errorText: (err: unknown) => string;
  /** Take the text back the editor's own way (e.g. browser undo). When left
   * out, Undo splices the kept snapshot back over the whole text. */
  undo?: () => boolean;
  /** The notices this surface shows; the mail words by default. */
  notices?: { appliedAll?: string; appliedOne?: string; undone?: string };
}

const CHANGED_WHILE_IMPROVING = 'The text was changed while improving. Keeping both versions.';
const NOTHING_TO_IMPROVE = 'Nothing to improve.';

/**
 * One "Improve my text" state machine for every writing surface: the mail
 * composer and the Workspaces document editors. The caller picks the text
 * (selection, cursor paragraph or the whole written body) and says how to
 * splice ranges back; this hook holds the request, the result pane state,
 * the take-one/take-all/undo flow and the changed-while-in-flight guard, so
 * there is only one version of the behaviour.
 */
export function useImproveText(options: UseImproveTextOptions) {
  const { send, getText, replace, errorText, undo: undoViaEditor, notices } = options;
  const appliedAll = notices?.appliedAll ?? 'Improvement applied to your message.';
  const appliedOne = notices?.appliedOne ?? 'Change applied to your message.';
  const undone = notices?.undone ?? 'Improvement undone.';

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [result, setResult] = useState<ImproveResult | null>(null);
  const [undoText, setUndoText] = useState<string | null>(null);

  /** Forget the undo point and any notice: used when the person edits by hand. */
  const forget = useCallback(() => {
    setUndoText(null);
    setNotice(null);
  }, []);

  const improve = useCallback(
    async ({ text, replaceStart, replaceEnd }: { text: string; replaceStart: number; replaceEnd: number }) => {
      setBusy(true);
      setError(null);
      setResult(null);
      setUndoText(getText());
      try {
        if (!text.trim()) {
          setError(NOTHING_TO_IMPROVE);
          return;
        }
        const answer = await send(text);
        setResult({
          original: text,
          improved: answer.improved,
          marked: answer.marked,
          replaceStart,
          replaceEnd,
          snapshot: getText(),
        });
      } catch (err) {
        setError(errorText(err));
      } finally {
        setBusy(false);
      }
    },
    [send, getText, errorText],
  );

  /** Splice one taken change in, or refuse over text typed meanwhile. */
  const applyChange = useCallback(
    (bodyStart: number, bodyEnd: number, improved: string): boolean => {
      const current = getText();
      const snapshot = result?.snapshot ?? null;
      if (snapshot !== null && current !== snapshot) {
        setError(CHANGED_WHILE_IMPROVING);
        return false;
      }
      if (!replace(bodyStart, bodyEnd, improved)) {
        return false;
      }
      setUndoText(current);
      setResult(null);
      setNotice(appliedOne);
      return true;
    },
    [getText, replace, result, appliedOne],
  );

  /** "Use this": splice every remaining change in at once. */
  const applyAll = useCallback((): boolean => {
    if (!result) return false;
    const current = getText();
    if (current !== result.snapshot) {
      setError(CHANGED_WHILE_IMPROVING);
      return false;
    }
    if (!replace(result.replaceStart, result.replaceEnd, result.improved)) {
      return false;
    }
    setUndoText(current);
    setResult(null);
    setNotice(appliedAll);
    return true;
  }, [getText, replace, result, appliedAll]);

  /** The editor's own undo when there is one, else the kept snapshot back. */
  const undo = useCallback(() => {
    if (!undoText) return;
    if (undoViaEditor) {
      undoViaEditor();
    } else {
      replace(0, getText().length, undoText);
    }
    setResult(null);
    setUndoText(null);
    setNotice(undone);
  }, [undoText, undoViaEditor, replace, getText, undone]);

  return {
    busy,
    error,
    setError,
    notice,
    setNotice,
    result,
    setResult,
    undoText,
    improve,
    applyChange,
    applyAll,
    undo,
    forget,
  };
}
