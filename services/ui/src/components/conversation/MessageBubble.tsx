import type { HTMLAttributes, ReactNode, Ref } from 'react';
import type { EffectKind } from '../../lib/messageEffects';
import EffectReveal from './EffectReveal';
import type { ConversationLook } from './looks';

interface MessageBubbleProps extends HTMLAttributes<HTMLDivElement> {
  look: ConversationLook;
  own: boolean;
  /** Other colours than the look's (a deleted or failed message, Jarvis). */
  tone?: string;
  /** Nothing but emoji: drawn large, without a bubble. */
  emojiOnly?: boolean;
  /** Open or picked. */
  ringed?: boolean;
  /** Sent with an effect; `play` is false for a message that must not play it (one I sent before). */
  effect?: { kind: EffectKind; id: string; sentAt?: number; play?: boolean };
  ref?: Ref<HTMLDivElement>;
  children: ReactNode;
}

/**
 * The bubble around a message, in both chats. What is inside (words, a picture,
 * an encrypted clip) and what a tap does stay with the chat that owns the data:
 * this part gets them as children and handlers and knows no server.
 */
export default function MessageBubble({ look, own, tone, emojiOnly = false, ringed = false, effect, className = '', children, ...rest }: MessageBubbleProps) {
  const shape = emojiOnly
    ? 'text-4xl leading-tight'
    : `whitespace-pre-wrap break-words rounded-3xl px-3.5 py-2 text-left text-[15px] leading-snug ${tone ?? (own ? look.bubble.own : look.bubble.theirs)} ${ringed ? look.ring : ''}`;
  return (
    <div {...rest} className={`relative select-text ${shape} ${className}`}>
      {children}
      {effect && <EffectReveal key={effect.id} {...effect} />}
    </div>
  );
}
