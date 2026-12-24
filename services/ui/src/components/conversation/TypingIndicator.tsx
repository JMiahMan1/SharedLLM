import type { ReactNode } from 'react';

/** Three dots in a bubble while someone is writing an answer, with who it is in words beside it. */
export default function TypingIndicator({ label, avatar, bubble, dot, testId }: { label: string; avatar?: ReactNode; bubble: string; dot: string; testId?: string }) {
  return (
    <div className="mb-2 flex items-end gap-2" data-testid={testId}>
      {avatar}
      <div className={`rounded-3xl rounded-bl-md px-4 py-3 ${bubble}`}>
        <span className="flex items-center gap-1" aria-hidden>
          {[0, 150, 300].map((delay) => (
            <span key={delay} className={`h-2 w-2 animate-bounce rounded-full motion-reduce:animate-none ${dot}`} style={{ animationDelay: `${delay}ms` }} />
          ))}
        </span>
      </div>
      <span className="mb-1 text-xs text-slate-500">{label}</span>
    </div>
  );
}
