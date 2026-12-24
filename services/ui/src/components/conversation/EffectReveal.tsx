import { useEffect, useState } from 'react';
import { EFFECTS, takeEffectTurn, type EffectKind } from '../../lib/messageEffects';
import ReactionBurst from './ReactionBurst';

/**
 * A message's effect: it plays over the bubble once per device, while the
 * message is recent, and a small line keeps saying what it was sent with.
 */
export default function EffectReveal({ kind, id, sentAt, play = true }: { kind: EffectKind; id: string; sentAt?: number; play?: boolean }) {
  const [playing, setPlaying] = useState(false);
  const effect = EFFECTS.find((e) => e.kind === kind);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- taking the turn writes storage, so it cannot happen while drawing
    if (play && takeEffectTurn(id, sentAt)) setPlaying(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one turn per message
  }, [id]);

  if (!effect) return null;
  return (
    <>
      <span className="mt-1 flex items-center gap-1 text-xs opacity-80" data-testid="message-effect" data-effect={kind}>
        <span aria-hidden>{effect.emoji}</span>
        <span>Sent with {effect.label.toLowerCase()}</span>
      </span>
      {playing && <ReactionBurst emoji={effect.emoji} kind={kind} onDone={() => setPlaying(false)} />}
    </>
  );
}
