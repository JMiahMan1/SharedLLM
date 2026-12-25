import { useState, type FC } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { MessagesSquare } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';

const SETTING = 'family_chat_backend';
const PRIMARY = 'min-h-11 rounded-lg bg-blue-600 px-4 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50';
const PLAIN = 'min-h-11 rounded-lg border border-white/10 bg-white/5 px-4 text-xs text-slate-200 hover:bg-white/10 disabled:opacity-50';
const COPY_KEY = ['old-chats-copy'];

type Backend = 'talk' | 'own';

const CHOICES: { value: Backend; name: string; text: string }[] = [
  { value: 'talk', name: 'Nextcloud Talk', text: 'Messages are kept in Nextcloud Talk.' },
  { value: 'own', name: 'Our own chat', text: 'Messages are kept by Jarvis at home, files in the household\'s Nextcloud.' },
];

function detail(err: unknown, otherwise: string): string {
  const said = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof said === 'string' && said ? said : otherwise;
}

/** Where the family chat lives, and the copying of the old chats (admins only). */
const FamilyChatServiceCard: FC = () => {
  const queryClient = useQueryClient();
  const [asked, setAsked] = useState<Backend | null>(null);

  const settings = useQuery({ queryKey: ['settings'], queryFn: () => api.getSettings() });
  const copy = useQuery({
    queryKey: COPY_KEY,
    queryFn: () => api.getOldChatsCopy(),
    refetchInterval: (query) => (query.state.data?.running ? 3000 : false),
  });

  const choose = useMutation({
    mutationFn: (value: Backend) => api.updateSetting(SETTING, value),
    onSuccess: async () => {
      setAsked(null);
      await queryClient.invalidateQueries({ queryKey: ['settings'] });
      toast.success('Family chat switched');
    },
    onError: (err) => toast.error(detail(err, 'The family chat could not be switched.')),
  });
  const start = useMutation({
    mutationFn: (what: 'messages' | 'files') => api.startOldChatsCopy(what),
    onSuccess: (state) => queryClient.setQueryData(COPY_KEY, state),
    onError: (err) => toast.error(detail(err, 'The copying could not be started.')),
  });

  const stored = settings.data?.find((row) => row.key === SETTING)?.value;
  const current: Backend = stored === 'own' ? 'own' : 'talk';
  const running = Boolean(copy.data?.running);
  const skipped = Object.entries(copy.data?.skipped ?? {});

  return (
    <section data-testid="family-chat-service" className="glass-panel space-y-3 p-4 md:p-6">
      <div className="flex items-center gap-2">
        <MessagesSquare size={16} className="shrink-0 text-slate-400" />
        <h4 className="text-sm font-semibold text-white">Family chat</h4>
      </div>
      {settings.isError ? (
        <p role="alert" className="text-xs text-red-400">Could not read which family chat is in use.</p>
      ) : settings.isLoading ? (
        <p className="text-xs text-slate-400">Loading...</p>
      ) : (
        <div role="radiogroup" aria-label="Where the family chat lives" className="space-y-2">
          {CHOICES.map(({ value, name, text }) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={current === value}
              disabled={choose.isPending}
              onClick={() => setAsked(value === current ? null : value)}
              className={`w-full min-h-11 rounded-lg border p-3 text-left ${current === value ? 'border-white/40 bg-white/10' : 'border-white/10 bg-black/30'}`}
            >
              <span className="block text-sm font-semibold text-white">{name}{current === value ? ' (in use)' : ''}</span>
              <span className="block text-xs text-slate-400">{text}</span>
            </button>
          ))}
        </div>
      )}
      {asked && (
        <div role="alert" className="space-y-2 rounded-lg border border-white/10 bg-black/30 p-3 text-xs text-slate-200">
          <p>
            {asked === 'own'
              ? 'Copy the old messages and files first, so that nothing is missing. Everybody uses the new chat within a few seconds.'
              : 'Messages written in our own chat stay there and do not appear in Nextcloud Talk.'}
          </p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={PRIMARY} disabled={choose.isPending} onClick={() => choose.mutate(asked)}>
              Switch for everybody
            </button>
            <button type="button" className={PLAIN} onClick={() => setAsked(null)}>Cancel</button>
          </div>
        </div>
      )}
      <div className="space-y-2 border-t border-white/10 pt-3 text-xs text-slate-300">
        <p>Copy from Nextcloud Talk. Starting it again only adds what is new; Talk itself is never changed.</p>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={PLAIN} disabled={running || start.isPending} onClick={() => start.mutate('messages')}>
            Copy messages
          </button>
          <button type="button" className={PLAIN} disabled={running || start.isPending} onClick={() => start.mutate('files')}>
            Copy files
          </button>
        </div>
        {copy.isError && <p role="alert" className="text-red-400">Could not read how far the copying is.</p>}
        {copy.data?.started_at !== undefined && (
          <div role="status">
            <p>
              {running ? 'Copying' : 'Last copy'}: {copy.data.messages ?? 0} messages looked at, {copy.data.files ?? 0} files
              {copy.data.rooms_found ? `, ${copy.data.rooms_done ?? 0} of ${copy.data.rooms_found} chats` : ''}.
            </p>
            {skipped.map(([reason, count]) => <p key={reason} className="text-slate-400">Left out: {count} ({reason})</p>)}
            {copy.data.error && <p role="alert" className="text-red-400">{copy.data.error}</p>}
          </div>
        )}
      </div>
    </section>
  );
};

export default FamilyChatServiceCard;
