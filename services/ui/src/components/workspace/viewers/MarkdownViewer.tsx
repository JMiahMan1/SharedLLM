import { useState } from 'react';
import { CodeEditor } from '../../editor/CodeEditor';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { cn } from '../../../lib/utils';

interface MarkdownViewerProps {
  value: string;
  onChange?: (value: string) => void;
  height?: string;
  readOnly?: boolean;
}

// The text on the left and how it will look on the right, live. A phone has no
// room for two halves, so there it is one or the other.
export function MarkdownViewer({ value, onChange, height = '100%', readOnly = false }: MarkdownViewerProps) {
  const [side, setSide] = useState<'write' | 'read'>('write');
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div role="group" aria-label="Write or read" className="flex shrink-0 gap-1 border-b border-white/10 p-1 md:hidden">
        {(['write', 'read'] as const).map((name) => (
          <button
            key={name}
            type="button"
            aria-pressed={side === name}
            onClick={() => setSide(name)}
            className={cn(
              'min-h-11 flex-1 rounded-lg text-sm font-medium',
              side === name ? 'bg-white/10 text-white' : 'text-slate-400',
            )}
          >
            {name === 'write' ? 'Write' : 'Read'}
          </button>
        ))}
      </div>
      <div className="flex min-h-0 flex-1">
        <div className={cn('min-w-0 flex-1 border-white/10 md:block md:border-r', side !== 'write' && 'hidden')}>
          <CodeEditor value={value} onChange={onChange} language="markdown" height={height} wordWrap="on" readOnly={readOnly} />
        </div>
        <div
          data-testid="ws-markdown-preview"
          className={cn('markdown-body min-w-0 flex-1 overflow-auto custom-scrollbar p-4 text-slate-200 md:block', side !== 'read' && 'hidden')}
        >
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{value}</ReactMarkdown>
        </div>
      </div>
    </div>
  );
}
