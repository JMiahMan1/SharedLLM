import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import * as mail from '../lib/mail';
import Mail, { protectedSpans } from './Mail';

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
    improveMailText: vi.fn(),
    createMailAccount: vi.fn(),
    updateMailAccount: vi.fn(),
    deleteMailAccount: vi.fn(),
    testMailAccount: vi.fn(),
    discoverMail: vi.fn(),
    getMailcowMailboxes: vi.fn(),
    linkMailcow: vi.fn(),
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
    vi.resetAllMocks();
    window.localStorage.clear();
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

  it('shows visible unread cues and a clear read/unread status in the reading pane', async () => {
    wrap();
    expect(await screen.findByTestId('mail-unread-4')).toBeTruthy();
    expect(screen.queryByTestId('mail-unread-3')).toBeNull();
    expect(screen.getByText('Unread')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Dinner plans/ }));
    expect((await screen.findByTestId('mail-read-status')).textContent).toBe('Unread');
    expect(screen.getByRole('button', { name: /Mark as read/ })).toBeTruthy();
  });

  it('detects remote images and only widens the reader CSP when asked', () => {
    expect(mail.mailHasRemoteImages('<img alt="x" src="https://images.example/pic.png">')).toBe(true);
    expect(mail.mailHasRemoteImages('<img src="data:image/png;base64,abc">')).toBe(false);
    expect(mail.mailReaderDocument('<p>hi</p>')).toContain("img-src data:;");
    expect(mail.mailReaderDocument('<p>hi</p>', true)).toContain('img-src data: https: http:;');
  });

  it('blocks remote images until they are loaded for that message', async () => {
    vi.mocked(mail.getMailMessage).mockResolvedValue({
      ...DETAIL,
      html_body: '<p>Hi</p><img src="https://images.example/pic.png">',
    });
    wrap();
    await screen.findByText('Dinner plans');
    fireEvent.click(screen.getByRole('button', { name: /Dinner plans/ }));

    const banner = await screen.findByTestId('mail-blocked-images');
    const cspOf = (doc: string | null) => /Content-Security-Policy" content="([^"]*)"/.exec(doc ?? '')?.[1] ?? '';
    const frame = screen.getByTestId('mail-html-body') as HTMLIFrameElement;
    const blockedCsp = cspOf(frame.getAttribute('srcdoc'));
    expect(blockedCsp).toContain('img-src data:;');
    expect(blockedCsp).not.toContain('https:');

    fireEvent.click(within(banner).getByRole('button', { name: 'Load images' }));
    expect(screen.queryByTestId('mail-blocked-images')).toBeNull();
    const loadedFrame = screen.getByTestId('mail-html-body') as HTMLIFrameElement;
    expect(cspOf(loadedFrame.getAttribute('srcdoc'))).toContain('img-src data: https: http:;');
  });

  it('always loads remote images when the mail setting is enabled', async () => {
    vi.mocked(mail.getMailMessage).mockResolvedValue({
      ...DETAIL,
      html_body: '<p>Hi</p><img src="https://images.example/pic.png">',
    });
    wrap();
    await screen.findByText('Dinner plans');
    fireEvent.click(screen.getByTestId('mail-settings-toggle'));
    const checkbox = screen.getByTestId('mail-always-load-images') as HTMLInputElement;
    expect(checkbox.checked).toBe(false);
    fireEvent.click(checkbox);
    expect(window.localStorage.getItem('sharedllm-mail-always-load-images')).toBe('1');

    fireEvent.click(screen.getByRole('button', { name: /Dinner plans/ }));
    const frame = (await screen.findByTestId('mail-html-body')) as HTMLIFrameElement;
    expect(screen.queryByTestId('mail-blocked-images')).toBeNull();
    expect(frame.getAttribute('srcdoc')).toContain('img-src data: https: http:;');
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

  it('improves the whole composed text', async () => {
    vi.mocked(mail.improveMailText).mockResolvedValue({
      ok: true,
      improved: 'Hello there, friend.',
      marked: [{ start: 0, end: 8, original: 'Hi there', improved: 'Hello there, friend.' }],
      notes: [],
    });
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Compose/ }));
    expect(screen.getByRole('heading', { name: 'New message' })).toBeTruthy();
    fireEvent.change(screen.getByLabelText('To'), { target: { value: 'person@example.invalid' } });
    fireEvent.change(screen.getByLabelText('Message body'), { target: { value: 'Hi there' } });
    fireEvent.click(screen.getByRole('button', { name: /Improve my text/ }));
    await waitFor(() => expect(screen.getByText('Suggested improvement')).toBeTruthy());
    expect(screen.getAllByText('Hi there').length).toBeGreaterThan(0);
    expect(screen.getByText(/^Hello there, friend\.$/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /^Take:/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Use this/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Keep mine/ })).toBeTruthy();
    expect(vi.mocked(mail.improveMailText).mock.calls[0][0]).toBe('Hi there');
  });

  it('takes one marked change inline', async () => {
    vi.mocked(mail.improveMailText).mockResolvedValue({
      ok: true,
      improved: 'Hello there, friend.',
      marked: [{ start: 0, end: 8, original: 'Hi there', improved: 'Hello there, friend.' }],
      notes: [],
    });
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Compose/ }));
    fireEvent.change(screen.getByLabelText('Message body'), { target: { value: 'Hi there' } });
    fireEvent.click(screen.getByRole('button', { name: /Improve my text/ }));
    await waitFor(() => expect(screen.getByText('Suggested improvement')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: /^Take:/ }));
    await waitFor(() => expect(screen.queryByText('Suggested improvement')).toBeNull());
    const body = screen.getByLabelText('Message body') as HTMLTextAreaElement;
    expect(body.value).toBe('Hello there, friend.');
  });

  it('keeps improvement pane open when text changed while in flight', async () => {
    vi.mocked(mail.improveMailText).mockResolvedValue({
      ok: true,
      improved: 'Hello there, friend.',
      marked: [{ start: 0, end: 8, original: 'Hi there', improved: 'Hello there, friend.' }],
      notes: [],
    });
    const user = userEvent.setup();
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Compose/ }));
    await user.type(screen.getByLabelText('Message body'), 'Hi there');
    fireEvent.click(screen.getByRole('button', { name: /Improve my text/ }));
    await waitFor(() => expect(screen.getByText('Suggested improvement')).toBeTruthy());
    // User changes the text while the improvement pane is open
    const bodyEl = screen.getByLabelText('Message body') as HTMLTextAreaElement;
    fireEvent.change(bodyEl, { target: { value: 'Hi there, changed!' } });
    // Verify the body actually changed in React state via the DOM
    expect(bodyEl.value).toBe('Hi there, changed!');
    fireEvent.click(screen.getByRole('button', { name: /^Take:/ }));
    await waitFor(() => expect(screen.getByText(/changed while improving/)).toBeTruthy());
    // Pane should still be open
    expect(screen.getByText('Suggested improvement')).toBeTruthy();
    // Body should still have the changed text, not the improvement
    const body = screen.getByLabelText('Message body') as HTMLTextAreaElement;
    expect(body.value).toBe('Hi there, changed!');
  });

  it('clears the improve Undo affordance on the next manual body edit', async () => {
    vi.mocked(mail.improveMailText).mockResolvedValue({
      ok: true,
      improved: 'Hello there, friend.',
      marked: [{ start: 0, end: 8, original: 'Hi there', improved: 'Hello there, friend.' }],
      notes: [],
    });
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Compose/ }));
    fireEvent.change(screen.getByLabelText('Message body'), { target: { value: 'Hi there' } });
    fireEvent.click(screen.getByRole('button', { name: /Improve my text/ }));
    await waitFor(() => expect(screen.getByText('Suggested improvement')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: /^Take:/ }));
    await waitFor(() => expect(screen.queryByText('Suggested improvement')).toBeNull());
    // Undo is offered right after taking the improvement
    expect(screen.getByRole('button', { name: 'Undo improvement' })).toBeTruthy();
    // A manual body edit consumes the snapshot: Undo disappears and the typed text stays
    fireEvent.change(screen.getByLabelText('Message body'), { target: { value: 'Hello there, friend. And more.' } });
    expect(screen.queryByRole('button', { name: 'Undo improvement' })).toBeNull();
    const body = screen.getByLabelText('Message body') as HTMLTextAreaElement;
    expect(body.value).toBe('Hello there, friend. And more.');
  });

  it('takes one of two changes, then the other, and undoes both', async () => {
    vi.mocked(mail.improveMailText).mockResolvedValue({
      ok: true,
      improved: 'Hello there,\nsee you tomorrow.',
      marked: [{ start: 0, end: 2, original: 'Hi', improved: 'Hello' }, { start: 24, end: 24, original: '', improved: ' tomorrow.' }],
      notes: [],
    });
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Compose/ }));
    const body = screen.getByLabelText('Message body') as HTMLTextAreaElement;
    fireEvent.change(body, { target: { value: 'Hi there,\nsee you' } });
    fireEvent.click(screen.getByRole('button', { name: /Improve my text/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Take: Hello' }));
    expect(body.value).toBe('Hello there,\nsee you');
    expect(screen.queryByRole('button', { name: 'Take: Hello' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Use this/ }));
    expect(body.value).toBe('Hello there,\nsee you tomorrow.');
    fireEvent.click(screen.getByRole('button', { name: 'Undo improvement' }));
    expect(body.value).toBe('Hi there,\nsee you');
  });

  it('shows an improve error when the route fails', async () => {
    vi.mocked(mail.improveMailText).mockRejectedValue(new Error('The model is busy.'));
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Compose/ }));
    fireEvent.change(screen.getByLabelText('Message body'), { target: { value: 'Hi there' } });
    fireEvent.click(screen.getByRole('button', { name: /Improve my text/ }));
    await waitFor(() => expect(screen.getByText(/The model is busy/)).toBeTruthy());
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

  const GOOD: mail.MailTestResult = {
    ok: true,
    results: [{ protocol: 'imap', name: 'Incoming mail (IMAP)', ok: true, steps: [{ step: 'read', ok: true, message: '2 folders' }] }],
  };
  const BAD: mail.MailTestResult = {
    ok: false,
    results: [{
      protocol: 'smtp', name: 'Outgoing mail (SMTP)', ok: false,
      steps: [{ step: 'sign_in', ok: false, message: 'The user name or password is wrong', hint: 'Check both.' }],
    }],
  };
  const OWN = {
    id: '7', label: 'Work', provider: 'generic_imap', from_address: 'me@example.com',
    imap_host: 'imap.example.com', imap_port: 993, imap_tls: true, imap_user: 'me@example.com',
    smtp_host: 'smtp.example.com', smtp_port: 587, smtp_tls: true, smtp_user: '',
  };

  const openChoices = async () => {
    fireEvent.click(await screen.findByTestId('mail-manage-accounts'));
    fireEvent.click(await screen.findByTestId('mail-account-add'));
  };

  it('finds the settings, tests them and only then adds the account', async () => {
    vi.mocked(mail.getMailcowMailboxes).mockResolvedValue({ configured: false, mailboxes: [], suggested: null });
    vi.mocked(mail.discoverMail).mockResolvedValue({
      found: true, source: 'dns',
      settings: { imap_host: 'imap.example.com', imap_port: 993, imap_tls: true, smtp_host: 'smtp.example.com', smtp_port: 587, smtp_tls: false },
    });
    vi.mocked(mail.testMailAccount).mockResolvedValue(GOOD);
    vi.mocked(mail.createMailAccount).mockResolvedValue(OWN);
    wrap();
    await openChoices();
    expect(screen.queryByTestId('mail-choice-mailcow')).toBeNull();
    fireEvent.click(screen.getByTestId('mail-choice-address'));
    fireEvent.change(screen.getByLabelText('Mail address'), { target: { value: 'me@example.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Find my settings' }));
    expect(((await screen.findByLabelText('Incoming server')) as HTMLInputElement).value).toBe('imap.example.com');
    expect(mail.createMailAccount).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Test and save' }));
    expect(await screen.findByText('The account is added.')).toBeTruthy();
    expect(vi.mocked(mail.createMailAccount).mock.calls[0][0]).toMatchObject({
      label: 'me@example.com', imap_user: 'me@example.com', imap_pass: 'secret', smtp_port: 587, smtp_tls: false,
    });
  });

  it('shows what failed and saves only when asked to', async () => {
    vi.mocked(mail.getMailcowMailboxes).mockRejectedValue(new Error('no'));
    vi.mocked(mail.testMailAccount).mockResolvedValue(BAD);
    vi.mocked(mail.createMailAccount).mockResolvedValue(OWN);
    wrap();
    await openChoices();
    fireEvent.click(screen.getByTestId('mail-choice-manual'));
    fireEvent.change(screen.getByLabelText('Mail address'), { target: { value: 'me@example.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret' } });
    fireEvent.change(screen.getByLabelText('Incoming server'), { target: { value: 'imap.example.com' } });
    fireEvent.change(screen.getByLabelText('Incoming user name'), { target: { value: 'me@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: 'Test and save' }));
    expect(await screen.findByText('The user name or password is wrong')).toBeTruthy();
    expect(mail.createMailAccount).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save anyway' }));
    await waitFor(() => expect(mail.createMailAccount).toHaveBeenCalled());
  });

  it('links a MailCow mailbox with only its password', async () => {
    vi.mocked(mail.getMailcowMailboxes).mockResolvedValue({
      configured: true, mailboxes: [{ address: 'casey@mail.invalid', name: 'Casey' }, { address: 'robin@mail.invalid', name: 'Robin' }],
      suggested: 'casey@mail.invalid',
    });
    vi.mocked(mail.linkMailcow).mockResolvedValueOnce(BAD).mockResolvedValueOnce(GOOD);
    wrap();
    await openChoices();
    fireEvent.click(await screen.findByTestId('mail-choice-mailcow'));
    expect(((await screen.findByRole('radio', { name: /Casey/ })) as HTMLInputElement).checked).toBe(true);
    fireEvent.change(screen.getByLabelText('Password of this mailbox'), { target: { value: 'mine' } });
    fireEvent.click(screen.getByRole('button', { name: 'Link this mailbox' }));
    expect(await screen.findByText('The user name or password is wrong')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Link this mailbox' }));
    expect(await screen.findByText('Your mailbox is linked.')).toBeTruthy();
    expect(mail.linkMailcow).toHaveBeenLastCalledWith('casey@mail.invalid', 'mine');
  });

  it('edits and deletes an own account, and leaves the shared one to an admin', async () => {
    vi.mocked(mail.getMailAccounts).mockResolvedValue([
      { id: 'primary', label: 'MailCow', provider: 'mailcow', from_address: 'casey@mail.invalid' }, OWN,
    ]);
    vi.mocked(mail.testMailAccount).mockResolvedValue(GOOD);
    vi.mocked(mail.updateMailAccount).mockResolvedValue(OWN);
    vi.mocked(mail.deleteMailAccount).mockResolvedValue(undefined);
    wrap();
    fireEvent.click(await screen.findByTestId('mail-manage-accounts'));
    expect(await screen.findByText('Set up by an admin')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Edit MailCow' })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Edit Work' }));
    expect((screen.getByLabelText('Incoming server') as HTMLInputElement).value).toBe('imap.example.com');
    fireEvent.change(screen.getByLabelText('Name for this account (optional)'), { target: { value: 'Office' } });
    fireEvent.click(screen.getByRole('button', { name: 'Test and save' }));
    await waitFor(() => expect(mail.updateMailAccount).toHaveBeenCalled());
    expect(vi.mocked(mail.testMailAccount).mock.calls[0][0]).toMatchObject({ account_id: '7' });
    const [id, patch] = vi.mocked(mail.updateMailAccount).mock.calls[0];
    expect(id).toBe('7');
    // Saved earlier as "TLS" on port 587, which could never connect.
    expect(patch).toMatchObject({ label: 'Office', smtp_port: 587, smtp_tls: false });
    expect(patch).not.toHaveProperty('imap_pass');

    fireEvent.click(await screen.findByRole('button', { name: 'Delete Work' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm delete Work' }));
    await waitFor(() => expect(mail.deleteMailAccount).toHaveBeenCalledWith('7'));
  });

  it('shows account manager when no mailbox is linked', async () => {
    vi.mocked(mail.getMailAccount).mockResolvedValue({ linked: false, address: null, provider: null });
    vi.mocked(mail.getMailAccounts).mockResolvedValue([]);
    wrap();
    expect(await screen.findByText('No mailbox linked yet')).toBeTruthy();
    fireEvent.click(screen.getByTestId('mail-manage-accounts'));
    expect(await screen.findByTestId('mail-account-manager')).toBeTruthy();
    expect(screen.getByText('No mail accounts yet.')).toBeTruthy();
  });
});

describe('protectedSpans', () => {
  const covers = (body: string, needle: string) => {
    const at = body.indexOf(needle);
    expect(at, `needle ${JSON.stringify(needle)} present`).toBeGreaterThanOrEqual(0);
    return protectedSpans(body).some((s) => s.start <= at && s.end >= at + needle.length);
  };

  it('protects email addresses, links and numbers from the spelling checker', () => {
    const body = 'Write to sam@example.com or see https://example.com/a at 5 o\'clock.';
    expect(covers(body, 'sam@example.com')).toBe(true);
    expect(covers(body, 'https://example.com/a')).toBe(true);
    expect(covers(body, '5')).toBe(true);
  });

  it('protects the quoted-mail attribution line and quoted lines', () => {
    const body = 'My answer here.\n\nOn Thu, 24 Dec 2026 09:00:00 -0700, Robin wrote:\n> Pasta or curry?';
    expect(covers(body, 'On Thu, 24 Dec 2026 09:00:00 -0700, Robin wrote:')).toBe(true);
    expect(covers(body, '> Pasta or curry?')).toBe(true);
  });

  it('leaves ordinary words unprotected', () => {
    const spans = protectedSpans('just some plain words');
    const at = 'just some plain words'.indexOf('plain');
    expect(spans.some((s) => s.start <= at && s.end >= at + 'plain'.length)).toBe(false);
  });
});
