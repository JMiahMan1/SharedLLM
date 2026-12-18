import type { FC } from 'react';
import { MusicAssistantUsersCard } from './MusicAssistantUsersCard';

/**
 * Music Assistant's own logins, surfaced on the Integrations page for
 * administrators instead of buried inside one integration's modal.
 *
 * Jarvis gives each member a Music Assistant account with a random password
 * nobody knows (the app signs in with a token), so an administrator sets a real
 * password here before that person signs in to Music Assistant itself. Nothing
 * about the accounts is changed by showing them.
 */
export const MusicAssistantAccountsSection: FC<{ isAdmin: boolean }> = ({ isAdmin }) => {
  if (!isAdmin) {
    return null;
  }
  return (
    <div className="mt-6 max-w-3xl space-y-2" data-testid="ma-accounts-admin">
      <p className="text-[10px] text-slate-500 leading-relaxed">
        Jarvis gives each member a Music Assistant account with a random password nobody knows,
        because the app signs in with a token. Set each person&apos;s password here — before they
        sign in to Music Assistant&apos;s own web interface.
      </p>
      <MusicAssistantUsersCard />
    </div>
  );
};
