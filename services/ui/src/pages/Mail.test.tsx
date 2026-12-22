import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import * as mail from '../lib/mail';
import Mail from './Mail';

vi.mock('../services/api', () => ({ api: {}, apiClient: {} }));
vi.mock('../lib/mail', async (importOriginal) => {
  const real = (await importOriginal()) as Record<string, unknown>;
  return {
    ...real,
    getMailAccount: vi.fn(),
    getMailAccounts: vi.fn(),
    getMailFolders: vi.fn(),
    getMailMessages: vi.fn(),
    getMailMessage: vi.fn(),
    searchMail: vi.fn(),
    testMailConnection: vi.fn(),
    sendMail: vi.fn(),
    saveDraft: vi.fn(),
    createMailAccount: vi.fn(),
    updateMailAccount: vi.fn(),
    deleteMailAccount: vi.fn(),
  };
});

const ACCOUNT: mail.MailAccount = { linked: true, address: 'casey@mail.invalid', provider: 'mailcow' };
const FOLDERS: mail.MailFolder[] = [
  { name: 'INBOX', flags: [], special_use: '' },
  { name: 'Sent', flags: [], special_use: 'sent' },
];
const MESSAGES: mail.MailMessagesPage = {
  folder: 'INBOX',
  page: 1,
  page_size: 25,
  total: 2,
  messages: [
    {
      uid: 4, subject: 'Dinner plans', sender: 'Robin <robin@mail.invalid>', date: '2026-12-20T10:00:00Z',
      seen: false, flagged: false, snippet: 'Pasta or curry?', size: 1200,
    },
    {
      uid: 3, subject: 'Garden notes', sender: 'Sam <sam@mail.invalid>', date: '2026-12-19T09:00:00Z',
      seen: true, flagged: true, snippet: 'Tomatoes are up', size: 900,
    },
  ],
};
const DETAIL: mail.MailMessageDetail = {
  uid: 4, subject: 'Dinner plans', sender: 'Robin <robin@mail.invalid>', date: '2026-12-20T10:00:00Z',
  seen: false, flagged: false, size: 1200, text_body: 'Pasta or curry?',
  html_body: '<p>Pasta or curry?</p>',
  attachments: [{ filename: 'menu.txt', content_type: 'text/plain', size: 12 }],
};

function wrap() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/mail']}>
        <Mail />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('the Mail page', () => {
  beforeEach(() => {
    vi.mocked(mail.getMailAccounts).mockResolvedValue([{ id: 'primary', label: 'MailCow', provider: 'mailcow', from_address: 'casey@mail.invalid' }]);
    vi.mocked(mail.getMailAccount).mockResolvedValue(ACCOUNT);
    vi.mocked(mail.getMailFolders).mockResolvedValue(FOLDERS);
    vi.mocked(mail.getMailMessages).mockResolvedValue(MESSAGES);
    vi.mocked(mail.getMailMessage).mockResolvedValue(DETAIL);
    vi.mocked(mail.searchMail).mockResolvedValue({ q: 'dinner', folder: 'INBOX', total: 1, messages: [MESSAGES.messages[0]] });
    vi.mocked(mail.testMailConnection).mockResolvedValue({
      imap: { ok: true, error: null },
      smtp: { configured: false, ok: null, error: 'No outgoing mail server is configured for the household' },
    });
  });

  it('says clearly when no mailbox is linked yet', async () => {
    vi.mocked(mail.getMailAccount).mockResolvedValue({ linked: false, address: null, provider: null });
    wrap();
    expect(await screen.findByText('No mailbox linked yet')).toBeTruthy();
    expect(screen.queryByTestId('mail-folders')).toBeNull();
    expect(mail.getMailMessages).not.toHaveBeenCalled();
  });

  it('lists the inbox and opens a message in a sandboxed reading pane', async () => {
    wrap();
    expect(await screen.findByText('Dinner plans')).toBeTruthy();
    expect(screen.getByRole('navigation', { name: 'Mail folders' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Dinner plans/ }));
    expect(await screen.findByRole('heading', { name: 'Dinner plans' })).toBeTruthy();
    await waitFor(() => expect(mail.getMailMessage).toHaveBeenCalledWith('INBOX', 4, expect.anything()));

    const frame = screen.getByTestId('mail-html-body') as HTMLIFrameElement;
    expect(frame.getAttribute('sandbox')).toBe('');
    expect(frame.getAttribute('srcdoc')).toContain("default-src 'none'");
    expect(screen.getByText('menu.txt')).toBeTruthy();
  });

  it('searches the folder and clears back to it', async () => {
    wrap();
    await screen.findByText('Dinner plans');
    fireEvent.change(screen.getByLabelText('Search mail'), { target: { value: 'dinner' } });
    fireEvent.click(screen.getByRole('button', { name: /Search/ }));
    await waitFor(() => expect(mail.searchMail).toHaveBeenCalledWith('INBOX', 'dinner', expect.anything()));

    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    expect((screen.getByLabelText('Search mail') as HTMLInputElement).value).toBe('');
    expect(screen.queryByRole('button', { name: 'Clear search' })).toBeNull();
  });

  it('checks the mailbox connection on request', async () => {
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Check connection/ }));
    expect(await screen.findByText('IMAP connected')).toBeTruthy();
    expect(screen.getByText('No outgoing mail server is configured')).toBeTruthy();
  });

  it('shows an error and retries loading the account', async () => {
    vi.mocked(mail.getMailAccount)
      .mockRejectedValueOnce(new Error('The mail service did not answer'))
      .mockResolvedValueOnce(ACCOUNT);
    wrap();
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('The mail service did not answer');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Dinner plans')).toBeTruthy();
  });

  it('pages older messages', async () => {
    vi.mocked(mail.getMailMessages).mockResolvedValue({ ...MESSAGES, total: 60 });
    wrap();
    await screen.findByText('Dinner plans');
    fireEvent.click(screen.getByRole('button', { name: /Older/ }));
    await waitFor(() => expect(mail.getMailMessages).toHaveBeenCalledWith('INBOX', 2, 25, expect.anything()));
  });

  it('opens and closes the folder drawer on a phone', async () => {
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Folders:/ }));
    expect(screen.getByRole('dialog', { name: 'Mail folders' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Close folders' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('composes and sends a message', async () => {
    vi.mocked(mail.sendMail).mockResolvedValue({ ok: true });
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Compose/ }));
    expect(screen.getByRole('heading', { name: 'New message' })).toBeTruthy();
    fireEvent.change(screen.getByLabelText('To'), { target: { value: 'person@example.invalid' } });
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'Hello' } });
    fireEvent.change(screen.getByLabelText('Message body'), { target: { value: 'Hi there' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/ }));
    await waitFor(() => expect(mail.sendMail).toHaveBeenCalled());
    const payload = vi.mocked(mail.sendMail).mock.calls[0][0] as { to: string; subject: string; body_text: string };
    expect(payload.to).toContain('person@example.invalid');
    expect(payload.subject).toBe('Hello');
  });

  it('replies to a message', async () => {
    vi.mocked(mail.sendMail).mockResolvedValue({ ok: true });
    wrap();
    fireEvent.click(await screen.findByText('Dinner plans'));
    await screen.findByRole('heading', { name: 'Dinner plans' });
    fireEvent.click(screen.getByRole('button', { name: /Reply/ }));
    expect(await screen.findByRole('heading', { name: 'Reply' })).toBeTruthy();
    expect((screen.getByLabelText('Subject') as HTMLInputElement).value).toContain('Re:');
  });

  it('adds a mail account from the manage accounts panel', async () => {
    vi.mocked(mail.createMailAccount).mockResolvedValue({ id: 'new-1', label: 'Work', provider: 'generic', from_address: 'me@example.com' });
    wrap();
    fireEvent.click(await screen.findByTestId('mail-manage-accounts'));
    expect(await screen.findByTestId('mail-account-manager')).toBeTruthy();
    fireEvent.click(screen.getByTestId('mail-account-add'));
    fireEvent.change(screen.getByLabelText('Account label *'), { target: { value: 'Work' } });
    fireEvent.change(screen.getByLabelText('From address'), { target: { value: 'me@example.com' } });
    fireEvent.change(screen.getByLabelText('IMAP host *'), { target: { value: 'imap.example.com' } });
    fireEvent.change(screen.getByLabelText('IMAP username *'), { target: { value: 'me@example.com' } });
    fireEvent.change(screen.getByLabelText('IMAP password *'), { target: { value: 'secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add account' }));
    await waitFor(() => expect(mail.createMailAccount).toHaveBeenCalled());
    const payload = vi.mocked(mail.createMailAccount).mock.calls[0][0] as mail.MailAccountConfigInput;
    expect(payload.label).toBe('Work');
    expect(payload.imap_host).toBe('imap.example.com');
    expect(payload.imap_user).toBe('me@example.com');
    expect(payload.imap_pass).toBe('secret');
  });

  it('edits and deletes a mail account', async () => {
    vi.mocked(mail.updateMailAccount).mockResolvedValue({ id: 'primary', label: 'Renamed', provider: 'mailcow', from_address: 'casey@mail.invalid' });
    vi.mocked(mail.deleteMailAccount).mockResolvedValue(undefined);
    wrap();
    fireEvent.click(await screen.findByTestId('mail-manage-accounts'));
    expect(await screen.findByText('MailCow')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Edit MailCow/i }));
    const labelInput = await screen.findByLabelText('Account label *');
    fireEvent.change(labelInput, { target: { value: 'Renamed' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(mail.updateMailAccount).toHaveBeenCalled());
    expect(vi.mocked(mail.updateMailAccount).mock.calls[0][0]).toBe('primary');

    fireEvent.click(screen.getByRole('button', { name: /Delete Renamed|Delete MailCow/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Confirm delete/i }));
    await waitFor(() => expect(mail.deleteMailAccount).toHaveBeenCalledWith('primary'));
  });

  it('shows account manager when no mailbox is linked', async () => {
    vi.mocked(mail.getMailAccount).mockResolvedValue({ linked: false, address: null, provider: null });
    vi.mocked(mail.getMailAccounts).mockResolvedValue([]);
    wrap();
    expect(await screen.findByText('No mailbox linked yet')).toBeTruthy();
    fireEvent.click(screen.getByTestId('mail-manage-accounts'));
    expect(await screen.findByTestId('mail-account-manager')).toBeTruthy();
    expect(screen.getByText('No mail accounts configured yet.')).toBeTruthy();
  });
});
