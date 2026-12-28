/* eslint-disable @typescript-eslint/no-explicit-any */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import CodeMirror, { ExternalChange } from '@uiw/react-codemirror';
import { javascript } from '@codemirror/lang-javascript';
import { python } from '@codemirror/lang-python';
import { html } from '@codemirror/lang-html';
import { css } from '@codemirror/lang-css';
import { json } from '@codemirror/lang-json';
import { markdown } from '@codemirror/lang-markdown';
import { yaml } from '@codemirror/lang-yaml';
import { vim as vimExtension } from '@replit/codemirror-vim';
import { EditorView } from '@codemirror/view';
import { diffHighlight, diffTheme } from './cmDiff';
import { cn } from '../../lib/utils';
import type { EditorLanguage } from '../../lib/editorLanguages';

export type { EditorLanguage } from '../../lib/editorLanguages';

const LANG_EXT: Record<EditorLanguage, any> = {
  markdown: markdown(),
  python: python(),
  javascript: javascript(),
  typescript: javascript({ typescript: true }),
  typescriptreact: javascript({ jsx: true }),
  json: json(),
  yaml: yaml(),
  html: html(),
  css: css(),
  shell: [],
  plaintext: [],
  diff: [diffHighlight, diffTheme],
};

const SETUP = {
  lineNumbers: true,
  foldGutter: true,
  highlightActiveLine: true,
  highlightActiveLineGutter: true,
  bracketMatching: true,
  closeBrackets: true,
  autocompletion: true,
  highlightSelectionMatches: true,
  indentOnInput: true,
  syntaxHighlighting: true,
};

// Words are written in these; in everything else a phone's keyboard must leave
// what is typed exactly as it is.
const PROSE: ReadonlySet<EditorLanguage> = new Set<EditorLanguage>(['markdown', 'plaintext']);

interface CodeEditorProps {
  value: string;
  onChange?: (value: string) => void;
  language?: EditorLanguage;
  readOnly?: boolean;
  height?: string | number;
  className?: string;
  minimap?: boolean;
  wordWrap?: 'on' | 'off';
  fontSize?: number;
  vim?: boolean;
  onEditorMount?: (view: any) => void;
}

export const CodeEditor = ({
  value,
  onChange,
  language = 'markdown',
  readOnly = false,
  height = '100%',
  className,
  wordWrap = 'on',
  fontSize = 14,
  vim = false,
  onEditorMount,
}: CodeEditorProps) => {
  // The page hears of every letter a moment after it was typed. The editor
  // library, handed such a slightly older text, put it back about a second
  // later and swallowed the last letters. So it only gets the text to start
  // with, and we tell our own echoes from a text that really came from outside.
  const [first] = useState(value);
  const [view, setView] = useState<EditorView | null>(null);
  const echoesRef = useRef<string[]>([]);
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  const report = useCallback((text: string) => {
    if (!onChangeRef.current) return;
    echoesRef.current.push(text);
    onChangeRef.current(text);
  }, []);

  const mounted = useCallback(
    (made: EditorView) => {
      setView(made);
      onEditorMount?.(made);
    },
    [onEditorMount],
  );

  useEffect(() => {
    const at = echoesRef.current.lastIndexOf(value);
    if (at >= 0) {
      echoesRef.current.splice(0, at + 1);
      return;
    }
    if (!view || view.state.doc.toString() === value) return;
    echoesRef.current = [];
    view.dispatch({
      changes: { from: 0, to: view.state.doc.length, insert: value },
      annotations: [ExternalChange.of(true)],
    });
  }, [value, view]);

  const extensions = useMemo(() => {
    const ext: any[] = [LANG_EXT[language] ?? []];
    if (PROSE.has(language)) {
      ext.push(
        EditorView.contentAttributes.of({ spellcheck: 'true', autocorrect: 'on', autocapitalize: 'sentences' }),
      );
    } else {
      // Code/config editors must never get writing help (owner prose-only rule).
      ext.push(
        EditorView.contentAttributes.of({ spellcheck: 'false', autocorrect: 'off', autocapitalize: 'off', 'data-no-writing-help': 'true' }),
      );
    }
    if (vim) ext.push(vimExtension());
    if (wordWrap === 'on') ext.push(EditorView.lineWrapping);
    ext.push(
      EditorView.theme({
        '&': {
          fontSize: `${fontSize}px`,
          fontFamily: "'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace",
          height: '100%',
        },
        '.cm-scroller': {
          fontFamily: "'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace",
          lineHeight: '1.6',
        },
        '.cm-gutters': { backgroundColor: 'transparent', border: 'none' },
        '&.cm-focused': { outline: 'none' },
      }),
    );
    return ext;
  }, [language, vim, wordWrap, fontSize]);

  return (
    <CodeMirror
      value={first}
      height={typeof height === 'number' ? `${height}px` : height}
      theme="dark"
      extensions={extensions}
      editable={!readOnly}
      readOnly={readOnly}
      onChange={report}
      onCreateEditor={mounted}
      className={cn('h-full text-sm', className)}
      basicSetup={SETUP}
    />
  );
};
