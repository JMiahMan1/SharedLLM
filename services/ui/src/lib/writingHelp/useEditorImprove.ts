import { useEffect, useRef, useState, type RefObject } from 'react';
import { applyText, improveTarget, plainText } from './editorImprove';
import { improveDocumentText, improveErrorText } from './documents';
import { useImproveText } from './useImproveText';

/** "Improve my text" for a rich editor: the marked text, else the paragraph with the cursor, else everything. */
export function useEditorImprove(editorRef: RefObject<HTMLElement | null>, on: boolean) {
  const [field, setField] = useState('');
  const [started, setStarted] = useState(false);
  const noAreaRef = useRef<HTMLTextAreaElement | null>(null);
  const read = () => (editorRef.current ? plainText(editorRef.current) : '');
  const help = useImproveText(
    noAreaRef, field, (next) => { if (editorRef.current) applyText(editorRef.current, next); }, field.length, on, improveDocumentText, improveErrorText, read,
  );
  // Only from the first use on: until then nobody needs to know what is being typed.
  useEffect(() => {
    if (!started) return undefined;
    const typed = (event: Event) => {
      const root = editorRef.current;
      if (root && event.target instanceof Node && root.contains(event.target)) setField(plainText(root));
    };
    document.addEventListener('input', typed);
    return () => document.removeEventListener('input', typed);
  }, [started, editorRef]);
  const improve = () => {
    const root = editorRef.current;
    if (!root) return;
    const text = plainText(root);
    const { start, end } = improveTarget(root) ?? { start: 0, end: text.length };
    setStarted(true);
    setField(text);
    void help.improveStretch(text, start, end);
  };
  return { ...help, improve };
}

export type EditorImprove = ReturnType<typeof useEditorImprove>;
