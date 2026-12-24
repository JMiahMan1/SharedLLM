import { Reply } from 'lucide-react';
import type { ConversationLook } from './looks';

/**
 * What a message answers, inside its bubble: who said it and the first lines of
 * it, or just one line ("Answering a photo") when there is no text to show.
 */
export default function ReplyQuote({ title, text, own, look, testId }: { title?: string; text?: string; own: boolean; look: ConversationLook; testId?: string }) {
  if (text === undefined)
    return (
      <span className="mb-1 flex items-center gap-1 text-xs font-semibold opacity-80" data-testid={testId}>
        <Reply size={11} aria-hidden />
        {title}
      </span>
    );
  return (
    <span className={`mb-1.5 block rounded-xl border-l-2 px-2 py-1 text-xs ${own ? look.quote.own : look.quote.theirs}`} data-testid={testId}>
      <span className="block font-semibold">{title}</span>
      <span className="line-clamp-2">{text}</span>
    </span>
  );
}
