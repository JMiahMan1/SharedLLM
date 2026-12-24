import type { LinkPreview } from '../../lib/privateLinkPreview';
import LinkCard, { LinkCardDraft, type DraftPreview } from '../conversation/LinkCard';
import { PRIVATE_LOOK } from '../conversation/looks';

export type { DraftPreview };

/** The shared link card in the private chat's look, drawn only from what was in the sealed message. */
export default function PrivateLinkCard({ preview, own }: { preview: LinkPreview; own: boolean }) {
  return <LinkCard preview={preview} own={own} look={PRIVATE_LOOK} ids="private-link" />;
}

/** The preview about to be sent, above the private chat's writing line. */
export function PrivateLinkDraft(props: { draft: DraftPreview; onDismiss: () => void }) {
  return <LinkCardDraft {...props} ids="private-link" />;
}
