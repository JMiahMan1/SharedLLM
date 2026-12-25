import { useQuery } from '@tanstack/react-query';
import { api } from '../services/api';
import { readLinkPreview, type LinkPreview } from '../lib/privateLinkPreview';

/**
 * The card of a link in the family chat, made by the household's own server and
 * shared by everything that shows it: the draft above the composer has it ready
 * for the message just sent. `null` is a link without a preview, which stays a
 * plain link; `undefined` is not known yet.
 */
export function useChatLinkPreview(room: string, url: string | null, enabled = true): { preview: LinkPreview | null | undefined; loading: boolean } {
  const { data, isFetching, isError } = useQuery({
    queryKey: ['chat-link-preview', url],
    // Not given up when the message is redrawn: the answer is wanted again a moment later.
    queryFn: async () => {
      const made = readLinkPreview(await api.getChatLinkPreview(room, url as string));
      return made?.url === url ? made : null;
    },
    enabled: Boolean(room && url) && enabled,
    staleTime: Infinity,
    gcTime: 60 * 60 * 1000,
    retry: false,
    refetchOnWindowFocus: false,
  });
  return { preview: isError ? null : data, loading: isFetching && data === undefined };
}
