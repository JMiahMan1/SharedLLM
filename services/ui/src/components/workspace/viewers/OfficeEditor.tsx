import { forwardRef, useCallback, useEffect, useEffectEvent, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';
import { FileType2, Loader2, Zap } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import { blobToBase64 } from '../../../lib/base64';
import { openOfficeText, type OfficeFormat } from '../../../lib/officeText';
import { fingerprint, keepDraft, takeDraft, type Draft } from '../../../lib/officeText/draft';
import { useEditorImprove } from '../../../lib/writingHelp/useEditorImprove';
import { useSpelling } from '../../../lib/writingHelp/useSpelling';
import { useAutoCorrect } from '../../../lib/writingHelp/useAutoCorrect';
import WritingVoice from '../../writing/WritingVoice';
import { WritingHelpAnswer, WritingHelpButtons } from '../../writing/EditorWritingHelp';
import SpellingCard from '../../writing/SpellingCard';
import { WordProcessorToolbar } from './WordProcessorToolbar';

export interface OfficeEditorHandle {
  /** Whether everything is in the file now. */
  save: () => Promise<boolean>;
  /** The unsaved words are not wanted; do not keep them when the tab goes. */
  discard: () => void;
}

interface OfficeEditorProps {
  /** Where the bytes of the file are. Read once: after a save this editor already shows what is in it. */
  url: string;
  format: OfficeFormat;
  workspaceId: string;
  path: string;
  /** Whether this tab is the one on the screen. */
  shown?: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  onSaved?: (file: Blob) => void;
}

/** Word and OpenDocument texts: read, write and check them. What the page cannot change stays in the file untouched. */
export const OfficeEditor = forwardRef<OfficeEditorHandle, OfficeEditorProps>(function OfficeEditor(
  { url, format, workspaceId, path, shown = true, onDirtyChange, onSaved }, ref,
) {
  const pageRef = useRef<HTMLDivElement>(null);
  const [source] = useState(url);
  const [opened, setOpened] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  // Counts the changes, so that words typed while a save is on its way still count as unsaved.
  const changesRef = useRef(0);

  const changed = useCallback(() => {
    changesRef.current += 1;
    setDirty(true);
    onDirtyChange?.(true);
  }, [onDirtyChange]);

  // What leaves the screen unsaved is put aside, and comes back when the document is opened again.
  const leavingRef = useRef<{ opened: Draft; name: [string, string]; dirty: boolean } | null>(null);
  useEffect(() => {
    leavingRef.current = opened && { opened, name: [workspaceId, path], dirty };
  }, [opened, workspaceId, path, dirty]);

  const cameBack = useEffectEvent((sameFile: boolean) => {
    changed();
    toast(sameFile ? 'Your unsaved changes are back.' : 'Your unsaved changes are back. The file was changed meanwhile; saving replaces it.');
  });
  const lookForDraft = useEffectEvent(() => takeDraft(workspaceId, path));
  useEffect(() => {
    let gone = false;
    (async () => {
      try {
        const bytes = await (await fetch(source)).arrayBuffer();
        const print = fingerprint(bytes);
        const file = await openOfficeText(bytes, format);
        const draft = gone ? undefined : lookForDraft();
        if (gone || draft) file.close();
        if (gone) return;
        setOpened(draft ?? { opened: file, words: [...file.root.childNodes], print });
        if (draft) cameBack(draft.print === print);
      } catch (e: unknown) {
        if (!gone) setError(`This document could not be opened: ${(e as Error)?.message || 'unknown error'}`);
      }
    })();
    return () => { gone = true; };
  }, [source, format]);

  useLayoutEffect(() => {
    const page = pageRef.current;
    if (!opened || !page) return undefined;
    page.replaceChildren(...opened.words);
    return () => {
      const leaving = leavingRef.current;
      const words = [...page.childNodes];
      if (leaving?.dirty) keepDraft(...leaving.name, { ...leaving.opened, words });
      else setTimeout(() => { if (!page.isConnected) opened.opened.close(); });
      opened.words = words;
    };
  }, [opened]);

  const editable = Boolean(opened?.opened.editable);
  const spelling = useSpelling(pageRef, editable && shown, changed);
  const improve = useEditorImprove(pageRef, editable && shown);
  const autoCorrect = useAutoCorrect(pageRef, editable && shown, changed);

  const save = useCallback(async (): Promise<boolean> => {
    if (!opened || !pageRef.current || saving) return false;
    if (!dirty) return true;
    setSaving(true);
    const until = changesRef.current;
    try {
      const file = await opened.opened.write(pageRef.current);
      await api.writeWorkspaceFileBase64(workspaceId, path, await blobToBase64(file));
      opened.print = fingerprint(await file.arrayBuffer());
      onSaved?.(file);
      if (changesRef.current === until) {
        setDirty(false);
        onDirtyChange?.(false);
      }
      toast.success(`Saved ${path.split('/').pop()}`);
      return true;
    } catch (e: unknown) {
      toast.error(`Save failed: ${(e as Error)?.message || 'unknown error'}`);
      return false;
    } finally {
      setSaving(false);
    }
  }, [opened, saving, dirty, workspaceId, path, onSaved, onDirtyChange]);
  useImperativeHandle(ref, () => ({
    save,
    discard: () => { if (leavingRef.current) leavingRef.current.dirty = false; },
  }), [save]);

  const exec = (command: string, value?: string) => {
    pageRef.current?.focus();
    document.execCommand('defaultParagraphSeparator', false, 'p');
    document.execCommand(command, false, value);
    changed();
  };

  if (error) {
    return (
      <div className="h-full flex items-center justify-center p-6">
        <div role="alert" className="text-sm text-red-300 bg-red-950/30 border border-red-500/30 rounded-xl px-4 py-3 max-w-lg">{error}</div>
      </div>
    );
  }
  if (!opened) {
    return (
      <div className="h-full flex items-center justify-center text-sm text-slate-400">
        <Loader2 size={16} className="animate-spin mr-2" /> Loading document...
      </div>
    );
  }
  return (
    <div className="h-full flex flex-col">
      <div className="flex flex-wrap items-center gap-1.5 px-3 py-0.5 border-b border-white/10 bg-[#0c1120] sm:py-1.5">
        <FileType2 size={14} className={`text-indigo-400 ${editable ? 'hidden sm:block' : ''}`} />
        <span className={`text-xs text-slate-400 ${editable ? 'hidden sm:block' : ''}`}>{opened.opened.kind}</span>
        {editable && <WritingHelpButtons spelling={spelling} improve={improve} />}
        {editable && <WritingVoice workspaceId={workspaceId} documentPaths={[path]} />}
        {autoCorrect.available && (
          <button
            type="button" role="switch" aria-checked={autoCorrect.on} aria-label="Correct while I type" onClick={autoCorrect.toggle}
            className={`flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs font-medium hover:bg-white/10 ${autoCorrect.on ? 'text-emerald-300' : 'text-slate-400'}`}
          >
            <Zap size={14} className="shrink-0" aria-hidden /> Correct while I type
          </button>
        )}
      </div>
      {editable && <WordProcessorToolbar onExec={exec} />}
      {editable && <WritingHelpAnswer improve={improve} />}
      <div className="flex-1 min-h-0 overflow-auto bg-white p-2 sm:p-8">
        <div
          ref={pageRef}
          contentEditable={editable}
          role={editable ? 'textbox' : undefined}
          aria-multiline={editable || undefined}
          aria-label={editable ? path.split('/').pop() : undefined}
          suppressContentEditableWarning
          spellCheck={false}
          onFocus={() => document.execCommand('defaultParagraphSeparator', false, 'p')}
          onInput={changed}
          onKeyDown={(event) => {
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
              event.preventDefault();
              event.stopPropagation();
              void save();
            }
          }}
          onClick={(event) => spelling.tapped(event.clientX, event.clientY)}
          className="office-page mx-auto max-w-3xl min-h-full rounded-sm px-4 py-6 shadow-lg outline-none sm:px-10 sm:py-8"
          style={{ fontSize: `${opened.opened.plain.size ?? 11}pt`, fontFamily: `${opened.opened.plain.font ? `'${opened.opened.plain.font}', ` : ''}Georgia, serif` }}
        />
      </div>
      {spelling.asked && <SpellingCard asked={spelling.asked} close={spelling.close} correct={spelling.correct} leave={spelling.leave} />}
    </div>
  );
});
