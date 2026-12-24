import { Fragment, useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight, MessageSquare, MessageSquarePlus, RefreshCw, FileText } from 'lucide-react';
import type { CuratorComment, CuratorFileDiffResponse } from '../../../types/curator';
import ReviewCommentBox from './ReviewComment';

/** Lightweight token highlighter for code lines in diff view. */
function highlightCode(text: string, language: string): React.ReactNode {
  if (!text.trim() || language === 'plaintext') {
    return <span>{text || ' '}</span>;
  }

  const tokens = tokenize(text, language);
  if (tokens.length === 1 && tokens[0].type === 'text') {
    return <span>{text || ' '}</span>;
  }

  return (
    <span>
      {tokens.map((t, i) => (
        <span key={i} className={tokenClass(t.type)}>
          {t.value}
        </span>
      ))}
    </span>
  );
}

interface Token { type: string; value: string; }

export type ReviewDiffHeaderAction = 'openFileList' | 'prevFile' | 'nextFile' | 'comment' | 'none';

function tokenize(text: string, language: string): Token[] {
  const rules: Record<string, RegExp[]> = {
    javascript: [
      /(\/\/.*$)/gm, // comments
      /(\/\*[\s\S]*?\*\/)/gm, // block comments
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)/g, // strings
      /(\b\d+(?:\.\d+)?\b)/g, // numbers
      /(\b(const|let|var|function|return|if|else|for|while|switch|case|default|break|continue|try|catch|finally|throw|new|this|super|class|extends|import|export|from|as|await|async|yield|typeof|instanceof|delete|void|in|of|do|with|debugger)\b)/g, // keywords
      /(\b(true|false|null|undefined)\b)/g, // literals
      /([{}()[\]];,.])/g, // punctuation
    ],
    python: [
      /(#.*$)/gm, // comments
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|"""(?:[^"]|\\.)*"""|'''(?:[^']|\\.)*''')/g, // strings
      /(\b\d+(?:\.\d+)?\b)/g, // numbers
      /(\b(def|class|if|elif|else|for|while|try|except|finally|raise|return|yield|import|from|as|with|lambda|global|nonlocal|assert|del|pass|break|continue|and|or|not|in|is|async|await)\b)/g, // keywords
      /(\b(True|False|None)\b)/g, // literals
      /([{}()[\]];,.@:])/g, // punctuation
    ],
    typescript: [
      /(\/\/.*$)/gm, // comments
      /(\/\*[\s\S]*?\*\/)/gm, // block comments
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)/g, // strings
      /(\b\d+(?:\.\d+)?\b)/g, // numbers
      /(\b(const|let|var|function|return|if|else|for|while|switch|case|default|break|continue|try|catch|finally|throw|new|this|super|class|extends|import|export|from|as|await|async|yield|typeof|instanceof|delete|void|in|of|do|with|debugger|interface|type|enum|namespace|abstract|implements|public|private|protected|readonly|static)\b)/g, // keywords
      /(\b(true|false|null|undefined)\b)/g, // literals
      /([{}()[\]];,.])/g, // punctuation
    ],
    tsx: [
      /(\/\/.*$)/gm,
      /(\/\*[\s\S]*?\*\/)/gm,
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)/g,
      /(\b\d+(?:\.\d+)?\b)/g,
      /(\b(const|let|var|function|return|if|else|for|while|switch|case|default|break|continue|try|catch|finally|throw|new|this|super|class|extends|import|export|from|as|await|async|yield|typeof|instanceof|delete|void|in|of|do|with|debugger|interface|type|enum|namespace|abstract|implements|public|private|protected|readonly|static)\b)/g,
      /(\b(true|false|null|undefined)\b)/g,
      /([{}()[\]];,.])/g,
    ],
    shell: [
      /(#.*$)/gm,
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')/g,
      /(\b\d+(?:\.\d+)?\b)/g,
      /(\b(if|then|else|elif|fi|for|while|until|do|done|case|esac|function|return|exit|break|continue|local|export|readonly|declare|set|unset|source|alias|unalias)\b)/g,
      /([{}()[\]];|&<>])/g,
    ],
    json: [
      /("(?:[^"\\]|\\.)*")\s*:/g, // keys
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\b\d+(?:\.\d+)?\b|true|false|null)/g, // values
    ],
    yaml: [
      /(#.*$)/gm,
      /(^[\s]*[\w-]+:)/gm, // keys
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\b\d+(?:\.\d+)?\b|true|false|null|~)/g, // values
    ],
    html: [
      /(<!--[\s\S]*?-->)/g,
      /(<[^>]+>)/g, // tags
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')/g, // attributes
    ],
    css: [
      /(\/\*[\s\S]*?\*\/)/g,
      /(\.[\w-]+|#[\w-]+|\[[^\]]+\])/g, // selectors
      /(\b[\w-]+\s*:)/g, // properties
      /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|#[0-9a-fA-F]{3,8}|\b\d+(?:\.\d+)?(?:px|em|rem|%|vh|vw|vmin|vmax)?\b)/g, // values
    ],
    markdown: [
      /(^#+\s.+$)/gm, // headings
      /(\*\*[^*]+\*\*|__[^_]+__)/g, // bold
      /(\*[^*]+\*|_[^_]+_)/g, // italic
      /(`[^`]+`)/g, // inline code
      /(\[[^\]]+\]\([^)]+\))/g, // links
    ],
  };

  const langRules = rules[language] ?? [];
  if (langRules.length === 0) return [{ type: 'text', value: text }];

  // Simple tokenizer: find all matches, sort by position, split
  const matches: Array<{ start: number; end: number; type: string; value: string }> = [];
  for (const regex of langRules) {
    let match;
    const localRegex = new RegExp(regex.source, regex.flags);
    while ((match = localRegex.exec(text)) !== null) {
      matches.push({ start: match.index, end: match.index + match[0].length, type: tokenTypeFromRegex(regex), value: match[0] });
      if (!regex.global) break;
    }
  }

  // Sort by start position, longer matches first for same start
  matches.sort((a, b) => a.start - b.start || b.end - a.end);

  // Filter overlapping matches (keep first/longest)
  const filtered: typeof matches = [];
  for (const m of matches) {
    const overlaps = filtered.some(f => m.start < f.end && m.end > f.start);
    if (!overlaps) filtered.push(m);
  }

  // Build tokens
  const tokens: Token[] = [];
  let lastEnd = 0;
  for (const m of filtered) {
    if (m.start > lastEnd) tokens.push({ type: 'text', value: text.slice(lastEnd, m.start) });
    tokens.push({ type: m.type, value: m.value });
    lastEnd = m.end;
  }
  if (lastEnd < text.length) tokens.push({ type: 'text', value: text.slice(lastEnd) });

  return tokens.length > 0 ? tokens : [{ type: 'text', value: text }];
}

function tokenTypeFromRegex(regex: RegExp): string {
  const s = regex.source;
  if (s.includes('comment') || s.startsWith('#') || s.startsWith('<!--') || s.startsWith('/\\*')) return 'comment';
  if (s.includes('string') || s.includes('"') || s.includes("'") || s.includes('`')) return 'string';
  if (s.includes('number') || s.includes('\\d')) return 'number';
  if (s.includes('keyword') || s.includes('const|let|var|function|def|class|if|else|for|while')) return 'keyword';
  if (s.includes('literal') || s.includes('True|False|None|true|false|null')) return 'literal';
  if (s.includes('punctuation') || s.includes('[{}\\[\\]();,.]')) return 'punctuation';
  if (s.includes('selector') || s.includes('\\.\\w') || s.includes('#\\w')) return 'selector';
  if (s.includes('property') || s.includes('\\w+\\s*:')) return 'property';
  if (s.includes('heading') || s.includes('#+\\s')) return 'heading';
  if (s.includes('bold') || s.includes('italic') || s.includes('inline code') || s.includes('link')) return 'markdown';
  return 'text';
}

function tokenClass(type: string, isDiff: boolean = false): string {
  if (isDiff) {
    // Diff colors use CSS variables defined in index.css -- they are not
    // remapped by theme-remap.css because those only target [data-site-theme-active].
    return 'self-normal';
  }
  switch (type) {
    case 'comment': return 'text-slate-500 italic';
    case 'string': return 'text-emerald-300';
    case 'number': return 'text-amber-300';
    case 'keyword': return 'text-violet-300 font-medium';
    case 'literal': return 'text-violet-300';
    case 'punctuation': return 'text-slate-300';
    case 'selector': return 'text-sky-300';
    case 'property': return 'text-sky-300';
    case 'heading': return 'text-amber-300 font-bold';
    case 'markdown': return 'text-sky-300';
    default: return 'text-slate-200';
  }
}

function languageFromPath(path: string): string {
  const ext = path.split('.').pop()?.toLowerCase() ?? '';
  const map: Record<string, string> = {
    ts: 'typescript',
    tsx: 'tsx',
    js: 'javascript',
    jsx: 'javascript',
    py: 'python',
    json: 'json',
    yaml: 'yaml',
    yml: 'yaml',
    html: 'html',
    htm: 'html',
    css: 'css',
    scss: 'css',
    sass: 'css',
    md: 'markdown',
    markdown: 'markdown',
    sh: 'shell',
    bash: 'shell',
    zsh: 'shell',
    fish: 'shell',
    txt: 'plaintext',
  };
  return map[ext] ?? 'plaintext';
}

type Side = 'old' | 'new';

interface ActiveComment {
  side: Side;
  line: number;
  startLine: number;
  text: string;
}

function commonPrefix(a: string, b: string): number {
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  return i;
}
function commonSuffix(a: string, b: string, prefix: number): number {
  let i = 0;
  while (
    i < a.length - prefix &&
    i < b.length - prefix &&
    a[a.length - 1 - i] === b[b.length - 1 - i]
  ) i++;
  return i;
}

function commentKey(path: string, side: Side, line: number, startLine: number): string {
  return `${path}:${side}:${line}:${startLine}`;
}

function CommentThread({ comments }: { comments: CuratorComment[] }) {
  if (comments.length === 0) return null;
  return (
    <div className="mx-2 my-2 space-y-2">
      {comments.map((c) => (
        <div
          key={c.id}
          className={`rounded-lg border px-3 py-2 text-sm ${
            c.author_kind === 'ai'
              ? 'border-amber-500/30 bg-amber-500/10'
              : 'border-sky-500/30 bg-sky-500/10'
          }`}
        >
          <div className="flex flex-wrap items-center gap-2 text-[11px] mb-1">
            <span className={`font-semibold ${c.author_kind === 'ai' ? 'text-amber-200' : 'text-sky-200'}`}>
              {c.author_kind === 'ai' ? 'AI finding' : (c.author || 'Person')}
            </span>
            {c.severity ? (
              <span className={`px-1.5 py-0.5 rounded-full border text-[10px] font-bold uppercase tracking-wide ${
                c.severity === 'high' ? 'text-rose-200 border-rose-400/40 bg-rose-500/10'
                  : c.severity === 'medium' ? 'text-amber-200 border-amber-400/40 bg-amber-500/10'
                  : 'text-slate-200 border-slate-400/30 bg-white/5'
              }`}>
                {c.severity}
              </span>
            ) : null}
            {c.outdated ? <span className="text-slate-400">(older code)</span> : null}
            {c.resolved ? <span className="text-emerald-300">resolved</span> : null}
          </div>
          <p className="text-slate-100 whitespace-pre-wrap break-words">{c.body}</p>
          {c.suggestion ? (
            <pre className="mt-2 text-xs font-mono text-emerald-100 bg-emerald-950/30 border border-emerald-500/20 rounded p-2 overflow-x-auto whitespace-pre-wrap break-words">
              {c.suggestion}
            </pre>
          ) : null}
        </div>
      ))}
    </div>
  );
}

export default function ReviewDiff({
  file,
  fileDiff,
  isLoading,
  error,
  viewMode,
  comments,
  draftComments,
  onSaveDraft,
  onCancelDraft,
  activeComment,
  onSetActiveComment,
  onPrevFile,
  onNextFile,
  onOpenFileList,
  fileIndex,
  fileCount,
}: {
  file: { path: string; status: string } | null;
  fileDiff: CuratorFileDiffResponse | undefined;
  isLoading: boolean;
  error: string | null;
  viewMode: 'unified' | 'side-by-side';
  comments: CuratorComment[];
  draftComments: Record<string, CuratorComment>;
  onSaveDraft: (path: string, side: Side, line: number, startLine: number, body: string, suggestion?: string) => void;
  onCancelDraft: (key: string) => void;
  activeComment: ActiveComment | null;
  onSetActiveComment: (c: ActiveComment | null) => void;
  onPrevFile: () => void;
  onNextFile: () => void;
  onOpenFileList?: () => void;
  fileIndex: number;
  fileCount: number;
}) {
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);

  const draftsForLine = (path: string, side: Side, line: number | null) => {
    if (line === null) return [];
    return Object.values(draftComments).filter((c) => c.path === path && c.side === side && c.line === line);
  };
  const commentsForLine = (path: string, side: Side, line: number | null) => {
    if (line === null) return [];
    return comments.filter((c) => c.path === path && c.side === side && c.line === line);
  };

  // Pair deleted/added lines within a hunk for intra-line highlighting.
  const paired = useMemo(() => {
    const map = new Map<string, string>(); // key -> other text
    if (!fileDiff) return map;
    // A wrong or truncated answer may carry no hunks at all; the guard below
    // then shows "Could not load this file" instead of crashing here.
    for (const hunk of fileDiff.hunks ?? []) {
      const lines = hunk.lines ?? [];
      for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        if (line.type === 'del') {
          // find next add
          let j = i + 1;
          while (j < lines.length && lines[j].type === 'del') j++;
          if (j < lines.length && lines[j].type === 'add') {
            map.set(`del:${hunk.header}:${i}`, lines[j].text);
            map.set(`add:${hunk.header}:${j}`, line.text);
          }
        }
      }
    }
    return map;
  }, [fileDiff]);

  if (!file) {
    return (
      <div className="flex-1 flex items-center justify-center text-slate-400 p-8 text-sm">
        Pick a file from the list to see its changes.
      </div>
    );
  }

  if (isLoading) {
    return (
      <div className="flex-1 p-4 space-y-3 animate-pulse" aria-label="Loading file" role="status">
        <div className="h-6 w-48 rounded bg-white/10" />
        <div className="h-4 w-full rounded bg-white/5" />
        <div className="h-4 w-5/6 rounded bg-white/5" />
        <div className="h-4 w-4/6 rounded bg-white/5" />
        <div className="h-4 w-full rounded bg-white/5" />
        <div className="h-4 w-3/4 rounded bg-white/5" />
        <span className="sr-only">Loading changes</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex-1 p-6">
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-rose-100">
          <p className="font-semibold">Could not load this file</p>
          <p className="text-sm mt-1 text-rose-200">{error}</p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-3 inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-white/10 border border-white/15 text-white font-semibold hover:bg-white/15 pointer-coarse:min-h-11"
          >
            <RefreshCw size={15} /> Try again
          </button>
        </div>
      </div>
    );
  }

  // Handle missing hunks (malformed response)
  if (!fileDiff?.hunks) {
    return (
      <div className="flex-1 p-6">
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-rose-100">
          <p className="font-semibold">Could not load this file</p>
          <p className="text-sm mt-1 text-rose-200">The file diff data is incomplete.</p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-3 inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-white/10 border border-white/15 text-white font-semibold hover:bg-white/15 pointer-coarse:min-h-11"
          >
            <RefreshCw size={15} /> Try again
          </button>
        </div>
      </div>
    );
  }

  const openComment = (side: Side, line: number | null, text: string) => {
    if (line === null) return;
    onSetActiveComment({ side, line, startLine: line, text });
  };

  const renderLineButton = (side: Side, line: number | null, text: string) => {
    const key = line === null ? '' : `${side}:${line}`;
    const isHovered = hoveredKey === key;
    return (
      <button
        type="button"
        onClick={() => openComment(side, line, text)}
        onMouseEnter={() => setHoveredKey(key)}
        onMouseLeave={() => setHoveredKey((k) => (k === key ? null : k))}
        className="group/ln relative w-full text-right px-2 py-0.5 text-slate-500 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/70 tabular-nums"
        aria-label={line === null ? 'No line' : `Comment on ${side === 'old' ? 'old' : 'new'} line ${line}`}
        disabled={line === null}
        data-line-number={line ?? undefined}
        data-line-side={side}
      >
        <span>{line ?? ''}</span>
        {line !== null && (isHovered) ? (
          <MessageSquarePlus size={12} className="absolute left-0.5 top-1 text-indigo-300" aria-hidden="true" />
        ) : null}
      </button>
    );
  };

  const renderActiveBox = (side: Side, line: number | null) => {
    if (!activeComment || line === null) return null;
    if (activeComment.side !== side || activeComment.line !== line) return null;
    const key = commentKey(file.path, side, line, activeComment.startLine);
    const existing = draftComments[key];
    return (
      <tr>
        <td colSpan={viewMode === 'side-by-side' ? 4 : 3} className="bg-slate-950/60">
          <ReviewCommentBox
            lineText={activeComment.text}
            initialBody={existing?.body ?? ''}
            initialSuggestion={existing?.suggestion ?? (existing ? undefined : undefined)}
            onSave={(body, suggestion) => onSaveDraft(file.path, side, line, activeComment.startLine, body, suggestion)}
            onCancel={() => { onCancelDraft(key); onSetActiveComment(null); }}
          />
        </td>
      </tr>
    );
  };

  const renderUnified = () => {
    const lang = languageFromPath(file.path);
    return (
      <table className="w-full border-collapse text-[13px] leading-6 font-mono min-w-[640px]">
        <colgroup>
          <col className="w-[56px]" />
          <col className="w-[56px]" />
          <col />
        </colgroup>
        <tbody>
          {(fileDiff?.hunks ?? []).map((hunk, hunkIdx) => (
            <Fragment key={`${hunk.header}-${hunkIdx}`}>
              <tr className="bg-sky-950/40 text-sky-200/90">
                <td colSpan={3} className="px-3 py-1.5 text-xs border-y border-sky-500/10 select-none">
                  {hunk.header}
                </td>
              </tr>
              {hunk.lines.map((line, lineIdx) => {
                const side: Side = line.type === 'del' ? 'old' : 'new';
                const lineNo = line.type === 'del' ? line.old : line.new;
                const other = paired.get(`${line.type}:${hunk.header}:${lineIdx}`);
                const lineComments = commentsForLine(file.path, side, lineNo);
                const lineDrafts = draftsForLine(file.path, side, lineNo);
                const rowBg = line.type === 'add'
                  ? 'bg-[var(--diff-add-bg)]'
                  : line.type === 'del'
                    ? 'bg-[var(--diff-del-bg)]'
                    : '';
                const textColor = line.type === 'add'
                  ? 'text-[var(--diff-add-fg)]'
                  : line.type === 'del'
                    ? 'text-[var(--diff-del-fg)]'
                    : 'text-slate-100';
                const sign = line.type === 'add' ? '+' : line.type === 'del' ? '−' : ' ';
                const signColor = line.type === 'add' ? 'text-[var(--diff-add-fg)]' : line.type === 'del' ? 'text-[var(--diff-del-fg)]' : 'text-slate-500';
                const codeContent = line.type === 'context' || other === undefined
                  ? <span>{line.text || ' '}</span>
                  : (
                    <span>
                      {(() => {
                        const pre = commonPrefix(line.text, other);
                        const suf = commonSuffix(line.text, other, pre);
                        const midEnd = Math.max(pre, line.text.length - suf);
                        const before = line.text.slice(0, pre);
                        const mid = line.text.slice(pre, midEnd);
                        const after = line.text.slice(midEnd);
                        if (!mid && !before && !after) return <span> </span>;
                        return (
                          <span>
                            {highlightCode(before, lang)}
                            {mid ? (
                              <mark
                                className={line.type === 'add'
                                  ? 'bg-[var(--diff-add-bg)] text-[var(--diff-add-fg)] rounded-[2px] px-0.5 font-semibold'
                                  : 'bg-[var(--diff-del-bg)] text-[var(--diff-del-fg)] rounded-[2px] px-0.5 font-semibold'}
                              >
                                {highlightCode(mid, lang)}
                              </mark>
                            ) : null}
                            {highlightCode(after, lang)}
                          </span>
                        );
                      })()}
                    </span>
                  );
                return (
                  <Fragment key={`${hunkIdx}-${lineIdx}`}>
                    <tr className={`${rowBg} hover:brightness-110`}>
                      <td className="align-top border-r border-white/5 select-none text-xs p-0">
                        {renderLineButton('old', line.old, line.text)}
                      </td>
                      <td className="align-top border-r border-white/5 select-none text-xs p-0">
                        {renderLineButton('new', line.new, line.text)}
                      </td>
                      <td className={`align-top px-3 py-0.5 whitespace-pre ${textColor}`}>
                        <span className={`inline-block w-4 select-none ${signColor}`} aria-hidden="true">{sign}</span>
                        {codeContent}
                      </td>
                    </tr>
                    {lineComments.length > 0 || lineDrafts.length > 0 ? (
                      <tr>
                        <td colSpan={3} className="bg-slate-950/50 border-y border-white/5">
                          <CommentThread comments={[...lineComments, ...lineDrafts]} />
                        </td>
                      </tr>
                    ) : null}
                    {renderActiveBox(side, lineNo)}
                  </Fragment>
                );
              })}
            </Fragment>
          ))}
        </tbody>
      </table>
    );
  };

  const renderSideBySide = () => {
    const lang = languageFromPath(file.path);
    // Build row pairs: context -> same row, del/add -> paired rows
    type Row = { left: { n: number | null; text: string; type: 'context' | 'del' | 'empty'; other?: string }; right: { n: number | null; text: string; type: 'context' | 'add' | 'empty'; other?: string }; hunkHeader?: string; key: string };
    const rows: Row[] = [];
    for (const hunk of fileDiff?.hunks ?? []) {
      rows.push({ hunkHeader: hunk.header, left: { n: null, text: '', type: 'empty' }, right: { n: null, text: '', type: 'empty' }, key: `h-${hunk.header}` });
      let i = 0;
      while (i < hunk.lines.length) {
        const l = hunk.lines[i];
        if (l.type === 'context') {
          rows.push({ left: { n: l.old, text: l.text, type: 'context' }, right: { n: l.new, text: l.text, type: 'context' }, key: `c-${hunk.header}-${i}` });
          i++;
        } else if (l.type === 'del') {
          const dels: typeof hunk.lines = [];
          while (i < hunk.lines.length && hunk.lines[i].type === 'del') { dels.push(hunk.lines[i]); i++; }
          const adds: typeof hunk.lines = [];
          while (i < hunk.lines.length && hunk.lines[i].type === 'add') { adds.push(hunk.lines[i]); i++; }
          const max = Math.max(dels.length, adds.length);
          for (let k = 0; k < max; k++) {
            const d = dels[k];
            const a = adds[k];
            rows.push({
              left: d ? { n: d.old, text: d.text, type: 'del', other: a?.text } : { n: null, text: '', type: 'empty' },
              right: a ? { n: a.new, text: a.text, type: 'add', other: d?.text } : { n: null, text: '', type: 'empty' },
              key: `p-${hunk.header}-${i}-${k}`,
            });
          }
        } else {
          // add without preceding del
          rows.push({ left: { n: null, text: '', type: 'empty' }, right: { n: l.new, text: l.text, type: 'add' }, key: `a-${hunk.header}-${i}` });
          i++;
        }
      }
    }

    const renderCode = (text: string, other: string | undefined, kind: 'context' | 'del' | 'add') => {
      if (kind === 'context' || other === undefined) {
        return highlightCode(text, lang);
      }
      const pre = commonPrefix(text, other);
      const suf = commonSuffix(text, other, pre);
      const midEnd = Math.max(pre, text.length - suf);
      const before = text.slice(0, pre);
      const mid = text.slice(pre, midEnd);
      const after = text.slice(midEnd);
      if (!mid && !before && !after) return <span> </span>;
      return (
        <span>
          {highlightCode(before, lang)}
          {mid ? (
            <mark
              className={kind === 'add'
                ? 'bg-emerald-400/40 text-emerald-50 rounded-[2px] px-0.5 font-semibold'
                : 'bg-rose-400/40 text-rose-50 rounded-[2px] px-0.5 font-semibold'}
            >
              {highlightCode(mid, lang)}
            </mark>
          ) : null}
          {highlightCode(after, lang)}
        </span>
      );
    };

    return (
      <table className="w-full border-collapse text-[13px] leading-6 font-mono min-w-[860px]">
        <colgroup>
          <col className="w-[56px]" />
          <col />
          <col className="w-[56px]" />
          <col />
        </colgroup>
        <thead>
          <tr className="text-xs text-slate-400 bg-black/20">
            <th className="text-left px-2 py-2 border-b border-white/10 font-medium" colSpan={2}>Before</th>
            <th className="text-left px-2 py-2 border-b border-white/10 font-medium border-l border-white/10" colSpan={2}>After</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            if (row.hunkHeader) {
              return (
                <tr key={row.key} className="bg-sky-950/40 text-sky-200/90">
                  <td colSpan={4} className="px-3 py-1.5 text-xs border-y border-sky-500/10 select-none">{row.hunkHeader}</td>
                </tr>
              );
            }
            const leftBg = row.left.type === 'del' ? 'bg-[var(--diff-del-bg)]' : row.left.type === 'context' ? '' : 'bg-black/10';
            const rightBg = row.right.type === 'add' ? 'bg-[var(--diff-add-bg)]' : row.right.type === 'context' ? '' : 'bg-black/10';
            const leftText = row.left.type === 'del' ? 'text-[var(--diff-del-fg)]' : 'text-slate-100';
            const rightText = row.right.type === 'add' ? 'text-[var(--diff-add-fg)]' : 'text-slate-100';
            const leftComments = commentsForLine(file.path, 'old', row.left.n);
            const leftDrafts = draftsForLine(file.path, 'old', row.left.n);
            const rightComments = commentsForLine(file.path, 'new', row.right.n);
            const rightDrafts = draftsForLine(file.path, 'new', row.right.n);
            const hasComments = leftComments.length + leftDrafts.length + rightComments.length + rightDrafts.length > 0;
            return (
              <Fragment key={row.key}>
                <tr className="hover:brightness-110">
                  <td className={`align-top border-r border-white/5 select-none text-xs p-0 ${leftBg}`}>{renderLineButton('old', row.left.n, row.left.text)}</td>
                  <td className={`align-top px-3 py-0.5 whitespace-pre ${leftBg} ${leftText}`}>
                    {row.left.type === 'del' ? <span className="inline-block w-4 select-none text-[var(--diff-del-fg)]" aria-hidden="true">−</span> : row.left.type === 'context' ? <span className="inline-block w-4 select-none text-slate-600" aria-hidden="true"> </span> : null}
                    {row.left.type !== 'empty' ? renderCode(row.left.text, row.left.other, row.left.type === 'del' ? 'del' : 'context') : null}
                  </td>
                  <td className={`align-top border-r border-l border-white/5 select-none text-xs p-0 ${rightBg}`}>{renderLineButton('new', row.right.n, row.right.text)}</td>
                  <td className={`align-top px-3 py-0.5 whitespace-pre ${rightBg} ${rightText}`}>
                    {row.right.type === 'add' ? <span className="inline-block w-4 select-none text-[var(--diff-add-fg)]" aria-hidden="true">+</span> : row.right.type === 'context' ? <span className="inline-block w-4 select-none text-slate-600" aria-hidden="true"> </span> : null}
                    {row.right.type !== 'empty' ? renderCode(row.right.text, row.right.other, row.right.type === 'add' ? 'add' : 'context') : null}
                  </td>
                </tr>
                {hasComments ? (
                  <tr>
                    <td colSpan={4} className="bg-slate-950/50 border-y border-white/5">
                      <CommentThread comments={[...leftComments, ...leftDrafts, ...rightComments, ...rightDrafts]} />
                    </td>
                  </tr>
                ) : null}
                {renderActiveBox('old', row.left.n)}
                {renderActiveBox('new', row.right.n)}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    );
  };

  return (
    <div className="flex-1 min-w-0 flex flex-col min-h-0" data-testid="review-diff">
      <div className="flex items-center justify-between gap-2 px-3 py-2 border-b border-white/10 bg-black/20 flex-wrap">
        <div className="min-w-0 flex-1 flex items-center">
          {/* On a phone the list is a sheet; on wider screens it is beside the code. */}
          {onOpenFileList ? (
            <button
              type="button"
              className="md:hidden inline-flex items-center justify-center gap-1.5 rounded-lg border border-white/10 bg-white/5 p-2 text-slate-200 hover:bg-white/10 pointer-coarse:min-h-11 pointer-coarse:min-w-11"
              aria-label="Open file list"
              onClick={onOpenFileList}
            >
              <FileText size={15} /> Files
            </button>
          ) : null}
          <p className="text-xs text-slate-500 hidden sm:block ml-2">File {fileIndex + 1} of {fileCount}</p>
          <h2 className="text-xs sm:text-base font-semibold text-white break-all leading-snug font-mono ml-2" title={file.path}>
            {file.path}
          </h2>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={onPrevFile}
            className="inline-flex items-center justify-center rounded-lg border border-white/10 bg-white/5 p-2 text-slate-200 hover:bg-white/10 pointer-coarse:min-h-11 pointer-coarse:min-w-11"
            aria-label="Previous file"
            title="Previous file (k)"
          >
            <ChevronLeft size={16} />
          </button>
          <span className="text-xs text-slate-500 hidden sm:inline px-2">{fileIndex + 1} / {fileCount}</span>
          <button
            type="button"
            onClick={onNextFile}
            className="inline-flex items-center justify-center rounded-lg border border-white/10 bg-white/5 p-2 text-slate-200 hover:bg-white/10 pointer-coarse:min-h-11 pointer-coarse:min-w-11"
            aria-label="Next file"
            title="Next file (j)"
          >
            <ChevronRight size={16} />
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-auto min-h-0" tabIndex={0} aria-label="Code changes" role="region">
        {fileDiff?.too_large ? (
          <div className="p-4 text-sm text-amber-200 bg-amber-500/10 border-b border-amber-500/20">
            This file is large. Showing the first part of the change.
          </div>
        ) : null}
        {fileDiff?.binary ? (
          <div className="p-6 text-sm text-slate-400">This file is binary, so there is no text difference to show.</div>
        ) : null}
        {!fileDiff?.binary && (fileDiff?.hunks?.length ?? 0) === 0 ? (
          <div className="p-6 text-sm text-slate-400">No text changes to show for this file.</div>
        ) : null}
        {!fileDiff?.binary && (fileDiff?.hunks?.length ?? 0) > 0 ? (
          <div className="min-w-0">
            {viewMode === 'side-by-side' ? renderSideBySide() : renderUnified()}
          </div>
        ) : null}
      </div>

      <div className="hidden sm:flex px-3 py-2 border-t border-white/10 text-[11px] text-slate-500 items-center gap-2">
        <MessageSquare size={12} />
        <span>Tap a line number to leave a comment.</span>
      </div>
    </div>
  );
}
