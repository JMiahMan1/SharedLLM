import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Lock, PenSquare, Pin, Search } from 'lucide-react';
import { listTimeLabel, previewLine, type TalkConversation } from './chatModel';
import ConversationAvatar from './ConversationAvatar';
import { findFamilyMember, type FamilyLookup } from './familyDirectory';
import { fixTimeSeconds } from '../geo/liveLocations';
import { userLocationsQuery } from '../../lib/wanderQueries';

interface ConversationListProps {
  conversations: TalkConversation[];
  activeToken: string;
  myActorIds: ReadonlySet<string>;
  loading: boolean;
  opening: boolean;
  onSelect: (token: string) => void;
  /** Open the new-chat sheet (a direct message or a group). */
  onNewChat: () => void;
  /** The conversation that opens on launch, marked with a pin. */
  defaultToken?: string;
  /** Who is who, for the pictures on direct messages. */
  people: FamilyLookup;
  /** Disable internal scroll - let parent handle scrolling. */
  disableScroll?: boolean;
}

/**
 * The inbox: search on top, newest conversation first, each row showing who
 * said what and when -- the layout WhatsApp, Messenger and iMessage share.
 */
export default function ConversationList({
  conversations,
  activeToken,
  myActorIds,
  loading,
  opening,
  onSelect,
  onNewChat,
  defaultToken,
  people,
  disableScroll = false,
}: ConversationListProps) {
  const [query, setQuery] = useState('');
  const { data: locations } = useQuery({ ...userLocationsQuery, staleTime: 30_000 });
  const around = useMemo(() => {
    const ids = new Set<string>();
    const entries = Object.entries(locations || {});
    let newest = 0;
    for (const [, loc] of entries) {
      const seen = fixTimeSeconds(loc);
      if (seen > newest) newest = seen;
    }
    // "Around" = shared a location recently (within 15 min of the latest family update).
    for (const [username, loc] of entries) {
      const seen = fixTimeSeconds(loc);
      if (loc && !loc.paused && seen > 0 && newest - seen < 15 * 60) ids.add(username.toLowerCase());
    }
    return ids;
  }, [locations]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    const sorted = [...conversations].sort(
      (a, b) => (b.last_message_timestamp ?? b.last_activity ?? 0) - (a.last_message_timestamp ?? a.last_activity ?? 0),
    );
    if (!q) return sorted;
    return sorted.filter(
      (c) => c.display_name.toLowerCase().includes(q) || (!c.private && (c.last_message || '').toLowerCase().includes(q)),
    );
  }, [conversations, query]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center justify-between px-1 pb-1.5">
        <h2 className="text-xl font-bold tracking-tight text-white sm:text-2xl">Chats</h2>
        <button
          type="button"
          className="flex min-h-11 min-w-11 items-center justify-center rounded-full bg-gradient-to-br from-purple-500 to-indigo-600 text-white shadow-lg shadow-purple-500/25 disabled:opacity-60"
          aria-label="New conversation"
          onClick={onNewChat}
          disabled={opening}
          data-testid="chat-new"
        >
          <PenSquare size={16} />
        </button>
      </div>

      <label className="relative mb-1.5 block">
        <Search size={14} className="pointer-events-none absolute left-3 top-1/2 z-10 -translate-y-1/2 text-slate-400" />
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search"
          aria-label="Search conversations"
          className="glass-input w-full rounded-full pl-8 text-base sm:text-sm"
        />
      </label>

      <ul className={`min-h-0 flex-1 overscroll-contain ${disableScroll ? 'lg:overflow-y-auto' : 'overflow-y-auto'}`} aria-label="Conversations">
        {visible.map((conversation) => {
          const unread = conversation.unread_messages ?? 0;
          const active = conversation.token === activeToken;
          const name = conversation.display_name || conversation.token;
          const showBadge = unread > 0 && !active;
          const person = conversation.type === 1 ? findFamilyMember(people, conversation.name, conversation.display_name) : undefined;
          const isAround = person ? around.has(person.username.toLowerCase()) : false;
          return (
            <li key={conversation.token}>
              <button
                type="button"
                onClick={() => onSelect(conversation.token)}
                aria-current={active ? 'true' : undefined}
                className={`flex w-full items-center gap-3 rounded-2xl px-2 py-2.5 text-left transition min-h-16 ${
                  active ? 'bg-purple-500/15' : showBadge ? 'bg-white/[0.03] hover:bg-white/[0.06]' : 'hover:bg-white/5'
                }`}
              >
                <ConversationAvatar conversation={conversation} people={people} size={52} around={isAround} />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline gap-2">
                    <span className={`truncate text-[15px] ${showBadge ? 'font-bold text-white' : 'font-semibold text-slate-100'}`}>
                      {name}
                    </span>
                    {conversation.private && (
                      <Lock size={12} className="shrink-0 text-rose-300" aria-label="Private, end to end encrypted" data-testid={`private-lock-${conversation.token}`} />
                    )}
                    {conversation.token === defaultToken && (
                      <Pin size={12} className="shrink-0 text-purple-300" aria-label="Opens on launch" />
                    )}
                    <span className={`ml-auto shrink-0 text-[11px] ${showBadge ? 'font-semibold text-purple-300' : 'text-slate-500'}`}>
                      {listTimeLabel(conversation.last_message_timestamp ?? conversation.last_activity)}
                    </span>
                  </span>
                  <span className="mt-0.5 flex items-center gap-2">
                    <span className={`truncate text-[13px] ${showBadge ? 'font-medium text-slate-200' : 'text-slate-400'}`}>
                      {previewLine(conversation, myActorIds)}
                    </span>
                    {showBadge && (
                      <span
                        data-testid={`unread-badge-${conversation.token}`}
                        aria-label={`${unread} unread`}
                        className="ml-auto flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full bg-purple-500 px-1.5 text-[11px] font-bold text-white shadow-[0_0_0_2px_rgba(168,85,247,0.18)]"
                      >
                        {conversation.unread_mention ? '@' : unread > 99 ? '99+' : unread}
                      </span>
                    )}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
        {visible.length === 0 && (
          <li className="px-4 py-10 text-center text-sm text-slate-500">
            {loading ? (
              'Loading conversations...'
            ) : query ? (
              `No chats match "${query}".`
            ) : (
              <div className="flex flex-col items-center">
                <svg width="72" height="72" viewBox="0 0 72 72" fill="none" aria-hidden="true" className="mb-3 text-purple-300/80">
                  <circle cx="36" cy="36" r="32" stroke="currentColor" strokeWidth="2" opacity="0.25" />
                  <path d="M24 28.5A4.5 4.5 0 0 1 28.5 24h15a4.5 4.5 0 0 1 4.5 4.5v9a4.5 4.5 0 0 1-4.5 4.5H33l-6.5 6v-6H28.5A4.5 4.5 0 0 1 24 37.5v-9Z" fill="currentColor" fillOpacity="0.12" stroke="currentColor" strokeWidth="1.8" />
                  <circle cx="31.5" cy="33" r="1.5" fill="currentColor" />
                  <circle cx="36" cy="33" r="1.5" fill="currentColor" />
                  <circle cx="40.5" cy="33" r="1.5" fill="currentColor" />
                </svg>
                <p className="font-medium text-slate-200">No chats yet</p>
                <p className="mt-1 max-w-[14rem] text-sm text-slate-400">Start a conversation with the pencil button above.</p>
              </div>
            )}
          </li>
        )}
      </ul>
    </div>
  );
}
