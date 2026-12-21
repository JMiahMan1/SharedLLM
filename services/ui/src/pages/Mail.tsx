import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Mail as MailIcon, Menu, Search, X } from 'lucide-react';
import PageHeader, { HEADER_ACTION } from '../components/ui/PageHeader';
import { CardSkeletons, ErrorRetry } from '../components/ui/StateViews';
import MailAccountBanner from '../components/mail/MailAccountBanner';
import MailFolderList from '../components/mail/MailFolderList';
import MailMessageList from '../components/mail/MailMessageList';
import MailReadingPane from '../components/mail/MailReadingPane';
import {
  folderLabel,
  getMailAccount,
  getMailFolders,
  getMailMessage,
  getMailMessages,
  mailErrorText,
  searchMail,
  type MailMessagesPage,
} from '../lib/mail';
import { cn } from '../lib/utils';

const PAGE_SIZE = 25;

/**
 * The Jarvis Email Client shell (docs/MAIL_PLATFORM_PLAN.md, Phase 1).
 *
 * Mobile-first: the message list and the reading pane are one screen at a time
 * on a phone (a message replaces the list, with a Back button), side by side
 * from a tablet up. Everything this page can see is the signed-in person's own
 * mailbox; there is no account picker and no admin view, by design.
 */
export default function Mail() {
  const [folder, setFolder] = useState('INBOX');
  const [page, setPage] = useState(1);
  const [draft, setDraft] = useState('');
  const [search, setSearch] = useState('');
  const [selectedUid, setSelectedUid] = useState<number | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const account = useQuery({ queryKey: ['mail', 'account'], queryFn: getMailAccount });
  const linked = account.data?.linked === true;

  const folders = useQuery({ queryKey: ['mail', 'folders'], queryFn: getMailFolders, enabled: linked });
  const messages = useQuery({
    queryKey: ['mail', 'messages', folder, page, search],
    queryFn: async (): Promise<Pick<MailMessagesPage, 'total' | 'messages'>> => {
      if (search) {
        const result = await searchMail(folder, search);
        return { total: result.total, messages: result.messages };
      }
      return getMailMessages(folder, page, PAGE_SIZE);
    },
    enabled: linked,
  });
  const detail = useQuery({
    queryKey: ['mail', 'message', folder, selectedUid],
    queryFn: () => getMailMessage(folder, selectedUid as number),
    enabled: selectedUid !== null,
  });

  const chooseFolder = (name: string) => {
    setFolder(name);
    setPage(1);
    setSearch('');
    setDraft('');
    setSelectedUid(null);
    setDrawerOpen(false);
  };

  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    setSearch(draft.trim());
    setPage(1);
    setSelectedUid(null);
  };

  const clearSearch = () => {
    setSearch('');
    setDraft('');
    setPage(1);
  };

  const folderName = folders.data?.find((entry) => entry.name === folder);
  const folderTitle = folderName ? folderLabel(folderName) : folder;
  const rows = messages.data?.messages ?? [];
  const total = messages.data?.total ?? 0;

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-4 pb-24" data-testid="mail-page">
      <PageHeader
        icon={MailIcon}
        title="Mail"
        subtitle="Your own mailbox: folders, messages and a safe reading pane."
      />

      {account.isLoading && (
        <CardSkeletons count={1} className="grid" height="h-20" label="Loading your mailbox" />
      )}
      {account.error && (
        <ErrorRetry
          title={mailErrorText(account.error, 'Could not load your mailbox')}
          onRetry={() => void account.refetch()}
        />
      )}
      {account.data && <MailAccountBanner account={account.data} />}

      {linked && (
        <>
          <form role="search" onSubmit={submitSearch} className="flex flex-wrap gap-2">
            <label className="sr-only" htmlFor="mail-search-input">
              Search mail
            </label>
            <input
              id="mail-search-input"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              maxLength={200}
              placeholder="Search this folder"
              className="min-h-11 min-w-0 flex-1 basis-48 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white placeholder:text-slate-500"
            />
            {search && (
              <button type="button" onClick={clearSearch} className={HEADER_ACTION} aria-label="Clear search">
                <X size={14} aria-hidden /> Clear
              </button>
            )}
            <button type="submit" className={HEADER_ACTION} disabled={!draft.trim()}>
              <Search size={14} aria-hidden /> Search
            </button>
          </form>

          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className={cn(HEADER_ACTION, 'md:hidden')}
            aria-haspopup="dialog"
          >
            <Menu size={14} aria-hidden /> Folders: {folderTitle}
          </button>

          <div className="flex min-h-0 flex-col gap-4 md:flex-row md:items-start">
            <aside className="hidden w-52 shrink-0 md:block">
              <MailFolderList
                folders={folders.data ?? []}
                active={folder}
                onSelect={chooseFolder}
                loading={folders.isLoading}
                error={folders.isError}
                onRetry={() => void folders.refetch()}
              />
            </aside>

            {drawerOpen && (
              <div
                className="fixed inset-0 z-50 flex md:hidden"
                role="dialog"
                aria-modal="true"
                aria-label="Mail folders"
                data-testid="mail-folder-drawer"
              >
                <button
                  type="button"
                  className="flex-1 bg-black/60"
                  aria-label="Close folders"
                  onClick={() => setDrawerOpen(false)}
                />
                <div className="w-72 max-w-[85vw] overflow-y-auto bg-slate-950 p-2">
                  <MailFolderList
                    folders={folders.data ?? []}
                    active={folder}
                    onSelect={chooseFolder}
                    loading={folders.isLoading}
                    error={folders.isError}
                    onRetry={() => void folders.refetch()}
                  />
                </div>
              </div>
            )}

            <section className={cn('min-w-0 flex-1', selectedUid !== null && 'hidden md:block')}>
              <MailMessageList
                messages={rows}
                selectedUid={selectedUid}
                onSelect={setSelectedUid}
                loading={messages.isLoading}
                error={messages.isError}
                onRetry={() => void messages.refetch()}
                page={page}
                pageSize={PAGE_SIZE}
                total={total}
                onPage={setPage}
                pageable={!search}
                searching={Boolean(search)}
                query={search}
              />
            </section>

            <section className={cn('min-w-0 flex-[1.2]', selectedUid === null && 'hidden md:block')}>
              <MailReadingPane
                detail={detail.data ?? null}
                loading={detail.isLoading}
                error={detail.isError}
                onRetry={() => void detail.refetch()}
                onClose={() => setSelectedUid(null)}
              />
            </section>
          </div>
        </>
      )}
    </div>
  );
}
