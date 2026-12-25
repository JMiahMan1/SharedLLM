import { useQuery } from '@tanstack/react-query';
import { api } from '../../services/api';

/** Today's stories. Asked again while the server still looks through an account for the first time. */
export function useMemoryStories() {
  return useQuery({
    queryKey: ['memories-stories'],
    queryFn: () => api.getMemoryStories(),
    staleTime: 10 * 60_000,
    refetchInterval: (q) => (Object.values(q.state.data?.sources ?? {}).some((s) => s.state === 'loading') ? 5000 : false),
  });
}
