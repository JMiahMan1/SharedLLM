import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { FileType2, Loader2, Zap } from 'lucide-react';
import { toast } from 'react-hot-toast';
import { api } from '../../../services/api';
import SpellingCard from '../../writing/SpellingCard';
import WritingVoice from '../../writing/WritingVoice';
import { WritingHelpAnswer, WritingHelpButtons } from '../../writing/EditorWritingHelp';
import { useSpelling } from '../../../lib/writingHelp/useSpelling';
import { useEditorImprove } from '../../../lib/writingHelp/useEditorImprove';
import { useAutoCorrect } from '../../../lib/writingHelp/useAutoCorrect';
import { WordProcessorToolbar } from './WordProcessorToolbar';

export interface MarkdownEditorHandle {
  save: () => Promise<void>;
  /** Stop the debounce and report the current rich text to the parent. */
  flush: () => Promise<string>;
  /** Replace the buffer with a freshly read file after a save conflict. */
  reload: (markdown: string) => void;
}

interface MarkdownEditorProps {
  workspaceId: string;
  path: string;
  initialMarkdown: string;
  onChange?: (markdown: string) => void;
  /** Hash of the file as opened, used to guard the standalone save path. */
  expectedSha?: string;
  /**
   * When present the parent performs the write, so every file kind shares the
   * same 409 conflict handling. It resolves false when the save did not land.
   */
  onSave?: (markdown: string) => Promise<boolean>;
  readOnly?: boolean;
}

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function inlineToHtml(text: string): string {
  let out = escapeHtml(text);
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/__([^_]+)__/g, '<strong>$1</strong>');
  out = out.replace(/(^|[^*])\*([^*]+)\*/g, '$1<em>$2</em>');
  out = out.replace(/~~([^~]+)~~/g, '<s>$1</s>');
  out = out.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, '<img src="$2" alt="$1" />');
  out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, '<a href="$2">$1</a>');
  return out;
}

function markdownToHtml(md: string): string {
  const lines = md.replace(/\r\n/g, '\n').split('\n');
  const html: string[] = [];
  let para: string[] = [];
  let inCode = false;
  let codeLines: string[] = [];
  let listType: 'ul' | 'ol' | null = null;
  let listItems: string[] = [];
  let inQuote = false;
  let quoteLines: string[] = [];

  const flushPara = () => {
    if (para.length) {
      html.push(`<p>${inlineToHtml(para.join(' '))}</p>`);
      para = [];
    }
  };
  const flushList = () => {
    if (listType && listItems.length) {
      const tag = listType === 'ol' ? 'ol' : 'ul';
      html.push(`<${tag}>${listItems.map((li) => `<li>${inlineToHtml(li)}</li>`).join('')}</${tag}>`);
    }
    listType = null;
    listItems = [];
  };
  const flushQuote = () => {
    if (inQuote && quoteLines.length) {
      html.push(`<blockquote>${markdownToHtml(quoteLines.join('\n'))}</blockquote>`);
    }
    inQuote = false;
    quoteLines = [];
  };

  for (const line of lines) {
    if (/^```/.test(line.trim())) {
      flushPara();
      flushList();
      flushQuote();
      if (inCode) {
        html.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
        codeLines = [];
        inCode = false;
      } else {
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      codeLines.push(line);
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      flushPara();
      flushList();
      if (!inQuote) inQuote = true;
      quoteLines.push(line.replace(/^\s*>\s?/, ''));
      continue;
    }
    flushQuote();
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flushPara();
      flushList();
      const level = heading[1].length;
      html.push(`<h${level}>${inlineToHtml(heading[2])}</h${level}>`);
      continue;
    }
    if (/^\s*([-*_])\s*([-*_ ]*)\1\s*\1\s*$/.test(line.trim()) || /^[-*_]{3,}\s*$/.test(line.trim())) {
      flushPara();
      flushList();
      html.push('<hr />');
      continue;
    }
    const ulMatch = line.match(/^\s*[-*+]\s+(.*)$/);
    const olMatch = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (ulMatch || olMatch) {
      flushPara();
      const cur = ulMatch ? 'ul' : 'ol';
      if (listType !== cur) {
        flushList();
        listType = cur;
      }
      listItems.push((ulMatch ? ulMatch[1] : olMatch![1]).trim());
      continue;
    }
    flushList();
    const trimmed = line.trim();
    if (trimmed === '') {
      flushPara();
      continue;
    }
    para.push(trimmed);
  }
  flushPara();
  flushList();
  flushQuote();
  if (inCode && codeLines.length) {
    html.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
  }
  return html.join('\n');
}

function htmlToMarkdown(root: HTMLElement): string {
  const out: string[] = [];
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = node.textContent ?? '';
      if (text.trim() || out.length === 0) out.push(text.replace(/\s+/g, ' '));
      return;
    }
    const el = node as HTMLElement;
    const tag = el.tagName.toLowerCase();
    const children = () => {
      const inner: string[] = [];
      for (const child of el.childNodes) {
        const before = out.length;
        walk(child);
        inner.push(out.splice(before).join(''));
      }
      return inner.join('');
    };
    switch (tag) {
      case 'h1': case 'h2': case 'h3': case 'h4': case 'h5': case 'h6': {
        out.push(`\n${'#'.repeat(Number(tag[1]))} ${children()}\n`);
        break;
      }
      case 'p': {
        const c = children();
        out.push(`\n${c.trim()}\n`);
        break;
      }
      case 'strong': case 'b': out.push(`**${children()}**`); break;
      case 'em': case 'i': out.push(`*${children()}*`); break;
      case 's': case 'del': out.push(`~~${children()}~~`); break;
      case 'code': out.push(`\`${children()}\``); break;
      case 'pre': {
        const c = children();
        out.push(`\n\`\`\`\n${c.replace(/\s+/g, ' ').trim()}\n\`\`\`\n`);
        break;
      }
      case 'a': out.push(`[${children()}](${el.getAttribute('href') ?? ''})`); break;
      case 'img': {
        const src = el.getAttribute('src') ?? '';
        const alt = el.getAttribute('alt') ?? '';
        out.push(`![${alt}](${src})`);
        break;
      }
      case 'ul': case 'ol': {
        const ordered = tag === 'ol';
        out.push('\n');
        const items = Array.from(el.children);
        items.forEach((li, i) => {
          out.push(`${ordered ? `${i + 1}.` : '-'} ${(li as HTMLElement).textContent ?? ''}\n`);
        });
        out.push('\n');
        break;
      }
      case 'li': break;
      case 'blockquote': out.push(`\n> ${children().trim()}\n`); break;
      case 'hr': out.push('\n---\n'); break;
      case 'br': out.push('\n'); break;
      case 'div': out.push(children()); break;
      default: out.push(children());
    }
  };
  walk(root);
  return out.join('').replace(/\n{3,}/g, '\n\n').trim() + '\n';
}

export const MarkdownEditor = forwardRef<MarkdownEditorHandle, MarkdownEditorProps>(function MarkdownEditor(
  { workspaceId, path, initialMarkdown, onChange, expectedSha, onSave, readOnly = false },
  ref,
) {
  const editorRef = useRef<HTMLDivElement>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const dirtyRef = useRef(false);
  const loadedPathRef = useRef<string | null>(null);
  const baseRef = useRef(initialMarkdown);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // The parent passes inline handlers (new functions every render). Refs keep
  // the callbacks below stable so typing never retriggers the loading effect.
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const onSaveRef = useRef(onSave);
  onSaveRef.current = onSave;

  const markDirty = useCallback((value: boolean) => {
    if (dirtyRef.current === value) return;
    dirtyRef.current = value;
    setDirty(value);
  }, []);

  // Rich text lives in the DOM until it is converted. Debounce the conversion
  // (the same markdown the source view uses) and hand it to the parent so the
  // tab buffer always holds the real text, including across Rich/Source flips.
  const emitChange = useCallback(() => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (!editorRef.current) return baseRef.current;
    const md = htmlToMarkdown(editorRef.current);
    onChangeRef.current?.(md);
    markDirty(md !== baseRef.current);
    return md;
  }, [markDirty]);

  const flush = useCallback(async () => emitChange(), [emitChange]);

  const reload = useCallback(
    (markdown: string) => {
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = null;
      baseRef.current = markdown;
      if (editorRef.current) editorRef.current.innerHTML = markdownToHtml(markdown);
      markDirty(false);
      onChangeRef.current?.(markdown);
    },
    [markDirty],
  );

  useEffect(() => {
    if (!editorRef.current) return;
    // Never clobber unsaved edits by reloading the same document.
    if (loadedPathRef.current === path && dirtyRef.current) return;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    editorRef.current.innerHTML = markdownToHtml(initialMarkdown);
    baseRef.current = initialMarkdown;
    loadedPathRef.current = path;
    if (dirtyRef.current) {
      markDirty(false);
      onChangeRef.current?.(initialMarkdown);
    }
  }, [initialMarkdown, path, markDirty]);

  useEffect(() => () => {
    if (timerRef.current) clearTimeout(timerRef.current);
  }, []);

  const scheduleChange = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(emitChange, 300);
  }, [emitChange]);

  const corrected = useCallback(() => {
    markDirty(true);
    scheduleChange();
  }, [markDirty, scheduleChange]);
  const spelling = useSpelling(editorRef, !readOnly, corrected);

  const improve = useEditorImprove(editorRef, !readOnly);
  const autoCorrect = useAutoCorrect(editorRef, 'document', corrected);

  const exec = useCallback(
    (command: string, value?: string) => {
      if (readOnly) return;
      editorRef.current?.focus();
      document.execCommand(command, false, value);
      markDirty(true);
      scheduleChange();
    },
    [markDirty, readOnly, scheduleChange],
  );

  const save = useCallback(async () => {
    if (readOnly || !dirtyRef.current || !editorRef.current) return;
    const md = emitChange();
    if (onSaveRef.current) {
      const ok = await onSaveRef.current(md);
      if (ok !== false) {
        baseRef.current = md;
        markDirty(false);
      }
      return;
    }
    // Standalone use (without a parent that owns conflicts): still guard the
    // write with the hash we were opened with.
    setSaving(true);
    try {
      await api.writeWorkspaceFile(workspaceId, path, md, expectedSha);
      baseRef.current = md;
      markDirty(false);
      toast.success(`Saved ${path}`);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : 'Save failed';
      toast.error(`Save failed: ${msg}`);
    } finally {
      setSaving(false);
    }
  }, [emitChange, expectedSha, markDirty, path, readOnly, workspaceId]);

  useImperativeHandle(ref, () => ({ save, flush, reload }), [save, flush, reload]);

  return (
    <div className="h-full flex flex-col">
      <div className="flex flex-wrap items-center gap-1.5 px-3 py-1.5 border-b border-white/10 bg-[#0c1120]">
        <FileType2 size={14} className="text-indigo-400" />
        <span className="text-xs text-slate-400">Markdown ({readOnly ? 'read-only rich editor' : 'rich editor'})</span>
        {!readOnly && <WritingHelpButtons spelling={spelling} improve={improve} />}
        {!readOnly && <WritingVoice workspaceId={workspaceId} documentPaths={[path]} />}
        {autoCorrect.available && (
          <button
            type="button" role="switch" aria-checked={autoCorrect.on} aria-label="Correct while I type" onClick={autoCorrect.toggle}
            className={`flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs font-medium hover:bg-white/10 ${autoCorrect.on ? 'text-emerald-300' : 'text-slate-400'}`}
          >
            <Zap size={14} className="shrink-0" aria-hidden /> Correct while I type
          </button>
        )}
      </div>
      {!readOnly && <WordProcessorToolbar onExec={exec} save={{ run: () => void save(), dirty, saving }} />}
      <WritingHelpAnswer improve={improve} />
      <div className="flex-1 min-h-0 overflow-auto bg-white p-8">
        <div
          ref={editorRef}
          contentEditable={!readOnly}
          suppressContentEditableWarning
          spellCheck={false}
          onInput={() => {
            markDirty(true);
            scheduleChange();
          }}
          onClick={(event) => spelling.tapped(event.clientX, event.clientY)}
          className="max-w-3xl mx-auto outline-none text-slate-900 leading-relaxed"
          style={{ fontFamily: 'Georgia, serif' }}
        />
      </div>
      {spelling.asked && <SpellingCard asked={spelling.asked} close={spelling.close} correct={spelling.correct} leave={spelling.leave} />}
      {saving && (
        <div className="absolute inset-0 flex items-center justify-center bg-black/30 z-10">
          <Loader2 size={24} className="animate-spin text-white" />
        </div>
      )}
    </div>
  );
});
