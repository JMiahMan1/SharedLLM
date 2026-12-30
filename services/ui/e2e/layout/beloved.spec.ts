import { test, expect as baseExpect, type Locator, type Page, type Route, type TestInfo } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages, CONVERSATIONS } from '../fixtures/familyPagesMocks';
import { screenFindings, settle, shot, quietHotReload, type Allowed } from '../fixtures/pageAudit';
import { measureContrast } from '../fixtures/contrast';
import { enlargeText, findCutText } from '../fixtures/cutText';
import pack from '../../src/themes/packs/jarvis-default.pack.json' with { type: 'json' };
import { deriveKey, makeVerifier, openRecord, randomBytes, sealMessage, sealRecord, toBase64, PBKDF2_ITERATIONS } from '../../src/lib/privateChatCrypto';

const expect = baseExpect.configure({ timeout: 20_000 });

/**
 * Beloved, the couple's page inside the private chat, on every form factor:
 * the home page with both pictures and the days-married counter, adding a
 * special day, today's devotion, a love note, a prayer marked prayed for and
 * answered, a date idea suggested, and Our details. The server is mocked and
 * the ciphertext is real: the test checks the server only ever receives sealed
 * records, nothing is readable after a lock, and nothing scrolls sideways. A
 * second test checks the entry point is never there for an administrator who
 * is not one of the couple, nor for a child or a teen.
 */

const PASSWORD = 'a long shared sentence';
const TOKEN = 'roombeloved1';
const SEC = Math.floor(Date.now() / 1000);
const WEDDING = '2016-04-09';

interface Run { mocks: HomeMocks; errors: string[]; found: string[] }

interface SealedRow { id: string; kind: string; at: number; updated_at: number; by: string; own: boolean; by_name: string; sealed: string }

interface Server {
  chat: Record<string, unknown>;
  records: SealedRow[];
  /** Every body the page sent to a Beloved route. */
  sent: Array<{ method: string; path: string; body: string }>;
  belovedCalls: number;
  /** The caller's children as identity knows them (the overview's `children`). */
  children?: Array<{ username: string; display_name: string; birth_date: string | null }>;
  /** Metadata-only reading signals; never sealed content. */
  activity: Array<{ who: string; what: string; at: number }>;
  prefs: { share_activity: boolean; encouragements: boolean; encourage_hour: number };
  /** Reading-signal posts, kept apart from the sealed-record traffic in `sent`. */
  seen: Array<{ what: string }>;
  /** What the two are called, when not Parent and Robin. */
  names?: [string, string];
  messages?: Array<Record<string, unknown>>;
}

async function serve(page: Page, server: Server): Promise<void> {
  let uiState: { tab: string | null; gallery_open: boolean; studio_open: boolean; active_job: unknown } = {
    tab: null, gallery_open: false, studio_open: false, active_job: null,
  };
  await page.route(/\/api\/(private-chat\/|communication\/talk\/(conversations|messages)(\?|$))/, async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    if (p === '/api/private-chat/status') {
      return route.fulfill({ json: { eligible: true, chats: [server.chat], min_iterations: PBKDF2_ITERATIONS, partners: [] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}` && req.method() === 'GET') return route.fulfill({ json: server.chat });
    // The thread's edits and reactions (none here).
    if (p === `/api/private-chat/chats/${TOKEN}/marks`) return route.fulfill({ json: { marks: [] } });
    // The gallery's sealed entries (the thread reads them to know what is in the gallery).
    if (p === `/api/private-chat/chats/${TOKEN}/gallery` && req.method() === 'GET') return route.fulfill({ json: { entries: [] } });
    // Metadata-only endpoints: answered here (not by the generic regex below)
    // so no reading signal or preference is mixed into the sealed-record traffic.
    const signal = new RegExp(`^/api/private-chat/chats/${TOKEN}/beloved/(seen|activity|prefs)$`).exec(p);
    if (signal) {
      if (signal[1] === 'seen') {
        const what = (req.postDataJSON() as { what: string }).what;
        server.seen.push({ what });
        return route.fulfill({ json: { shared: server.prefs.share_activity, notified: false } });
      }
      if (signal[1] === 'activity') {
        return route.fulfill({ json: { me: 'parent', activity: server.activity } });
      }
      if (req.method() === 'PUT') {
        server.prefs = { ...server.prefs, ...(req.postDataJSON() as Partial<typeof server.prefs>) };
      }
      return route.fulfill({ json: server.prefs });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/beloved/ui-state`) {
      if (req.method() === 'PUT') {
        const patch = req.postDataJSON() as Partial<typeof uiState>;
        uiState = { ...uiState, ...patch };
      }
      return route.fulfill({ json: uiState });
    }
    // The couple's cycle support is off unless both opt in; keep the Support tab out of these tests.
    if (p === `/api/private-chat/chats/${TOKEN}/beloved/cycle-support`) {
      return route.fulfill({ json: { available: false } });
    }
    // Media events endpoint for beloved: the gateway answers with a map of event id to event.
    if (p === `/api/private-chat/chats/${TOKEN}/beloved/media-events`) {
      return route.fulfill({ json: { me: 'parent', events: {} } });
    }
    // The study picker in Our details: no books chosen, and a household with no Calibre.
    if (p === `/api/private-chat/chats/${TOKEN}/beloved/study-sources`) {
      const current = { enabled: false, books: [], chapter_index: 0, updated_at: SEC };
      if (req.method() === 'PUT') return route.fulfill({ json: { ...current, ...(req.postDataJSON() as object) } });
      return route.fulfill({ json: current });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/beloved/calibre-books`) {
      return route.fulfill({ json: { available: false, books: [], reason: 'Calibre is not available right now.' } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/beloved/study/today`) {
      return route.fulfill({ json: { study: null, enabled: false, books_count: 0 } });
    }
    const beloved = new RegExp(`^/api/private-chat/chats/${TOKEN}/beloved(?:/([a-z]+))?(?:/([0-9a-f]{32}))?$`).exec(p);
    if (beloved) {
      server.belovedCalls += 1;
      const [, kind, id] = beloved;
      if (req.method() !== 'GET') server.sent.push({ method: req.method(), path: p, body: req.postData() ?? '' });
      if (req.method() === 'GET') {
        return route.fulfill({ json: { me: 'parent', records: server.records, children: server.children ?? [], couple: [
          { username: 'parent', display_name: server.names?.[0] ?? 'Parent', avatar: null, family_role: 'father', me: true },
          { username: 'robin', display_name: server.names?.[1] ?? 'Robin', avatar: null, family_role: 'mother', me: false },
        ] } });
      }
      if (req.method() === 'POST' && kind) {
        const body = req.postDataJSON() as { sealed: string; notify?: boolean };
        // Numbered by what was sent, so an id is never reused after a delete.
        const row: SealedRow = { id: (server.sent.length + 1).toString(16).padStart(32, 'b'), kind, at: Math.floor(Date.now() / 1000),
          updated_at: Math.floor(Date.now() / 1000), by: 'parent', own: true, by_name: 'Parent', sealed: body.sealed };
        server.records.push(row);
        return route.fulfill({ json: { ...row, notified: Boolean(body.notify) } });
      }
      const row = server.records.find((r) => r.id === id);
      if (!row) return route.fulfill({ status: 404, json: { detail: 'No such record.' } });
      if (req.method() === 'PUT') {
        row.sealed = (req.postDataJSON() as { sealed: string }).sealed;
        row.updated_at += 1;
        return route.fulfill({ json: row });
      }
      server.records = server.records.filter((r) => r.id !== id);
      return route.fulfill({ json: { deleted: id } });
    }
    if (p === '/api/communication/talk/conversations') {
      const own = [{ token: TOKEN, display_name: 'Private chat', type: 2, private: true, last_message: 'Encrypted message',
        last_message_actor: 'Robin', last_message_actor_id: 'robin', last_message_timestamp: SEC - 30, last_activity: SEC - 30,
        unread_messages: 0, last_common_read: 0, last_read: 0, can_moderate: true, storage: 'store' }];
      return route.fulfill({ json: { status: 'SUCCESS', detail: { conversations: [...own, ...CONVERSATIONS] } } });
    }
    // The private chat's messages are the gateway's own, never Talk's.
    if (p === `/api/private-chat/chats/${TOKEN}/messages`) {
      return route.fulfill({ json: { status: 'SUCCESS', source: 'store', detail: { messages: server.messages ?? [] } } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/messages/wait`) {
      await new Promise((r) => setTimeout(r, 1500));
      return route.fulfill({ json: { status: 'SUCCESS', source: 'store', detail: { messages: [] } } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/read`) {
      return route.fulfill({ json: { status: 'SUCCESS', source: 'store', detail: { token: TOKEN, last_read: 0, unread_messages: 0 } } });
    }
    return route.fallback();
  });
  // A short passage, as the Bible service answers a single verse.
  await page.route(/\/api\/bible\/passages/, (route) => route.fulfill({ json: {
    version: 'tst', requested: 'x', reference: 'Made-up 1:1', spans: [], count: 1,
    verses: [{ version: 'tst', osis: 'Gen', book_name: 'Genesis', chapter: 1, verse: 1, reference: 'Genesis 1:1',
      text: 'A made-up verse for the test, about love that is patient and kind.' }],
  } }));
}

async function setup(): Promise<{ server: Server; key: CryptoKey }> {
  const kdf = { salt: toBase64(randomBytes(16)), iterations: PBKDF2_ITERATIONS };
  const key = await deriveKey(PASSWORD, kdf);
  const row = async (id: string, kind: string, record: object, by = 'robin'): Promise<SealedRow> => ({
    id, kind, at: SEC - 3600, updated_at: SEC - 3600, by, own: by === 'parent', by_name: by === 'parent' ? 'Parent' : 'Robin',
    sealed: await sealRecord(key, record),
  });
  const server: Server = {
    chat: { token: TOKEN, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin', created_by: 'robin', created_at: SEC - 86400,
      version: 1, kdf: { name: 'PBKDF2-SHA256', ...kdf }, verifier: await makeVerifier(key), beloved: true },
    records: [
      await row('a'.repeat(32), 'profile', { b: 'profile', wedding: WEDDING, birthdays: { robin: '1990-07-04' } }),
      await row('c'.repeat(32), 'note', { b: 'note', text: 'Thank you for the coffee this morning.' }),
    ],
    sent: [],
    belovedCalls: 0,
    activity: [],
    prefs: { share_activity: true, encouragements: true, encourage_hour: 19 },
    seen: [],
  };
  return { server, key };
}

async function open(page: Page, server: Server, me?: Record<string, unknown>, unlock = true): Promise<Run> {
  await quietHotReload(page);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  await serve(page, server);
  if (me) await page.route('**/api/users/me', (route) => route.fulfill({ json: me }));
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  // Beloved is its own standalone page now (not inside the private chat).
  await page.goto('/beloved');
  if (!unlock) return { mocks, errors, found: [] };
  await expect(page.getByTestId('private-lock')).toBeVisible();
  await page.getByTestId('private-password').fill(PASSWORD);
  await page.getByTestId('private-unlock').click();
  await expect(page.getByTestId('beloved')).toBeVisible();
  return { mocks, errors, found: [] };
}

async function check(page: Page, info: TestInfo, run: Run, where: string, scope: Locator, allowed: Allowed[] = []): Promise<void> {
  await settle(page);
  run.found.push(...await screenFindings(page, scope, where, allowed));
  await shot(page, info, where.replace(/\W+/g, '-'));
}

/** Click a Beloved tab, works on desktop (side rail) and mobile (bottom bar). */
async function goBelovedTab(page: Page, beloved: Locator, tab: string): Promise<void> {
  const rail = beloved.getByTestId(`beloved-rail-${tab}`);
  const bottom = beloved.getByTestId(`beloved-tab-${tab}`);
  // Desktop has the rail; mobile has the bottom bar. Only one is visible.
  if (await rail.isVisible({ timeout: 1000 }).catch(() => false)) {
    await rail.click();
  } else {
    await bottom.click();
  }
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

test.describe('Beloved on every form factor', () => {
  test.describe.configure({ timeout: 180_000 });

  test('home, special days, today, notes and prayer, date ideas, details; sealed throughout and gone on lock', async ({ page }, info) => {
    const { server, key } = await setup();
    const run = await open(page, server);

    // Beloved opens as its own standalone page (no longer inside the private chat).
    const beloved = page.getByTestId('beloved');
    await expect(beloved).toBeVisible();
    const home = beloved.getByTestId('beloved-home');
    await expect(home).toBeVisible();
    // Both of them, side by side, and how long they have been married.
    await expect(home.getByRole('img', { name: 'Parent' })).toBeVisible();
    await expect(home.getByRole('img', { name: 'Robin' })).toBeVisible();
    await expect(home.getByTestId('beloved-names')).toHaveText('Parent & Robin');
    await expect(home.getByTestId('beloved-counter')).toContainText('days married');
    await expect(home.getByTestId('beloved-counter')).toContainText('years');
    await expect(home.getByTestId('beloved-verse')).toContainText('patient and kind');
    await expect(home.getByTestId('beloved-latest-note')).toContainText('Thank you for the coffee');
    // The day's tip and the one metadata-only visit signal, with no activity yet.
    await expect(home.getByTestId('beloved-tip')).toBeVisible();
    await expect(home.getByTestId('beloved-tip-link')).toBeVisible();
    await expect(home.getByTestId('beloved-today-strip')).toHaveCount(0);
    await expect.poll(() => server.seen.filter((s) => s.what === 'page').length).toBe(1);
    await expect(home.getByTestId('beloved-heart-back-card')).toBeVisible();
    await expect(home.getByTestId('beloved-heart-back')).toBeVisible();
    await check(page, info, run, 'beloved home', beloved);

    await home.getByTestId('beloved-heart').click();
    await expect.poll(() => server.records.filter((r) => r.kind === 'heart').length).toBe(1);
    expect(JSON.parse(server.sent.find((s) => s.path.endsWith('/heart'))!.body).notify).toBe(true);

    // Special days: the anniversary, Robin's birthday, milestones, and one of their own.
    await goBelovedTab(page, beloved, 'days');
    const days = beloved.getByTestId('beloved-days');
    await expect(days.getByText(/wedding anniversary/)).toBeVisible();
    await expect(days.getByText("Robin's birthday")).toBeVisible();
    await expect(days.getByText(/days married/).first()).toBeVisible();
    await days.getByTestId('beloved-day-name').fill('The day we got engaged');
    await days.getByTestId('beloved-day-date').fill('2015-12-24');
    await days.getByTestId('beloved-day-add').click();
    await expect(days.getByText('The day we got engaged')).toBeVisible();
    await check(page, info, run, 'beloved days', beloved);

    // Today: the verse, a devotion and a question, marked done and answered.
    await goBelovedTab(page, beloved, 'today');
    const today = beloved.getByTestId('beloved-today');
    await expect(today.getByTestId('beloved-verse-text')).toContainText('patient and kind');
    await expect(today.getByTestId('beloved-reflection')).not.toBeEmpty();
    await expect(today.getByTestId('beloved-question')).not.toBeEmpty();
    await today.getByTestId('beloved-answer').fill('Walking together after dinner.');
    await today.getByTestId('beloved-devotion-done').click();
    await expect(today.getByTestId('beloved-devotion-done')).toContainText('Done today');
    await check(page, info, run, 'beloved today', beloved);

    // Notes and prayer.
    await goBelovedTab(page, beloved, 'notes');
    const notes = beloved.getByTestId('beloved-notes');
    await notes.getByTestId('beloved-note-input').fill('Counting the hours until tonight.');
    await notes.getByTestId('beloved-note-send').click();
    await expect(notes.getByText('Counting the hours until tonight.')).toBeVisible();
    await notes.getByTestId('beloved-prayer-input').fill('Wisdom for the new job.');
    await notes.getByTestId('beloved-prayer-add').click();
    const prayer = notes.getByTestId('beloved-prayer').filter({ hasText: 'Wisdom for the new job.' });
    await expect(prayer).toBeVisible();
    await prayer.getByTestId('beloved-prayed').click();
    await expect(prayer).toContainText('prayed 1 time');
    await check(page, info, run, 'beloved notes and prayer', beloved);
    await prayer.getByTestId('beloved-answered-open').click();
    await prayer.getByTestId('beloved-answer-how').fill('The offer came on Friday.');
    await prayer.getByTestId('beloved-answered-save').click();
    const answered = notes.getByTestId('beloved-answered');
    await expect(answered).toContainText('The offer came on Friday.');
    await check(page, info, run, 'beloved answered prayer', beloved);

    // Date ideas: suggest one, then mark it done.
    await goBelovedTab(page, beloved, 'dates');
    const dates = beloved.getByTestId('beloved-dates');
    const idea = dates.getByTestId('beloved-idea').first();
    const ideaTitle = (await idea.locator('span').nth(1).textContent()) ?? '';
    await idea.getByTestId('beloved-idea-suggest').click();
    const suggested = dates.getByTestId('beloved-suggested');
    await expect(suggested).toContainText(ideaTitle);
    expect(JSON.parse(server.sent.filter((s) => s.path.endsWith('/idea')).at(-1)!.body).notify).toBe(true);
    await check(page, info, run, 'beloved date ideas', beloved);
    await suggested.getByTestId('beloved-idea-done').click();
    await expect(dates.getByTestId('beloved-idea-had')).toContainText(ideaTitle);

    // Our details: the shared settings sheet.
    await beloved.getByTestId('beloved-settings-open').click();
    const sheet = page.getByTestId('beloved-settings');
    await expect(sheet.getByTestId('beloved-wedding')).toHaveValue(WEDDING);
    await sheet.getByTestId('beloved-share-activity').uncheck();
    await expect.poll(() => server.prefs.share_activity).toBe(false);
    await sheet.getByTestId('beloved-encouragements').uncheck();
    await expect.poll(() => server.prefs.encouragements).toBe(false);
    await sheet.getByTestId('beloved-encourage-hour').selectOption('8');
    await expect.poll(() => server.prefs.encourage_hour).toBe(8);
    await sheet.getByTestId('beloved-first-date').fill('2014-02-14');
    await check(page, info, run, 'beloved details', sheet);
    await sheet.getByTestId('beloved-settings-save').click();
    await expect(sheet).toHaveCount(0);

    // The server only ever received sealed records: none of what was written is readable in what was sent.
    const sentText = JSON.stringify(server.sent);
    for (const secret of ['engaged', '2015-12-24', 'Counting the hours', 'Wisdom for the new job', 'The offer came', 'Walking together',
      '2014-02-14', WEDDING, ideaTitle]) {
      expect(sentText, secret).not.toContain(secret);
    }
    for (const s of server.sent.filter((x) => x.method !== 'DELETE')) expect(JSON.parse(s.body).sealed).toContain('```jarvis-envelope');
    // And the records do open with the chat's key, to exactly what was written.
    const profiles = server.records.filter((r) => r.kind === 'profile');
    expect(await openRecord(key, profiles[0].sealed)).toMatchObject({ b: 'profile', wedding: WEDDING, firstDate: '2014-02-14' });

    // Going to the background locks the chat: Beloved and everything decrypted are gone.
    await page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await expect(page.getByTestId('private-lock')).toBeVisible();
    await expect(page.getByTestId('beloved')).toHaveCount(0);
    for (const text of ['Counting the hours', 'Thank you for the coffee', 'Wisdom for the new job', 'days married']) {
      await expect(page.getByText(text)).toHaveCount(0);
    }
    expect(await page.locator('img[src^="blob:"]').count()).toBe(0);
    done(run);
  });

  // In Jarvis OS the page follows the person's theme; as its own app it has two of its own.
  for (const theme of pack.themes.filter((t) => t.scope !== 'android_widget')) {
    test(`every section is readable in the ${theme.name} theme`, async ({ page }, info) => {
      const { server } = await setup();
      await page.addInitScript((id) => localStorage.setItem('jarvis_site_theme_id', id), theme.id);
      await open(page, server, undefined, false);
      await expect(page.locator('html')).toHaveAttribute('data-theme-id', theme.id);
      const least = theme.id.startsWith('beloved-') ? 4.5 : 3;
      const poor: string[] = [];
      const read = async (where: string) => {
        await settle(page);
        for (const f of await page.evaluate(measureContrast, least)) poor.push(`${where} ${f.ratio} "${f.text}" ${f.fg} on ${f.bg} [${f.cls}]`);
        await shot(page, info, `theme-${theme.id}-${where}`);
      };
      await expect(page.getByTestId('private-lock')).toBeVisible();
      await read('lock');
      await page.getByTestId('private-password').fill(PASSWORD);
      await page.getByTestId('private-unlock').click();
      const beloved = page.getByTestId('beloved');
      await expect(beloved).toBeVisible();
      for (const tab of ['home', 'days', 'today', 'notes', 'dates', 'justus', 'chat']) {
        await goBelovedTab(page, beloved, tab);
        await read(tab);
      }
      await beloved.getByTestId('beloved-settings-open').click();
      await expect(page.getByTestId('beloved-settings')).toBeVisible();
      await read('details');
      expect(poor, poor.join('\n')).toEqual([]);
    });
  }

  /** A couple with long names who really use it: long notes, many days, plans, prayers and messages. */
  async function realLife(): Promise<Server> {
    const { server, key } = await setup();
    const [me, spouse] = ['Christopher-James', 'Alexandria Catherine'];
    const day = (offset: number) => {
      const d = new Date();
      d.setDate(d.getDate() + offset);
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    };
    const long = 'Thank you for getting up with the children this morning and letting me sleep, for the coffee you left on the counter with that little note, and for the way you listened last night even though you were tired. I noticed all of it and I love you more than I know how to say.';
    let n = 0;
    const add = async (kind: string, record: object, own = false) => {
      n += 1;
      server.records.push({ id: n.toString(16).padStart(32, 'd'), kind, at: SEC - 3600 * n, updated_at: SEC - 3600 * n,
        by: own ? 'parent' : 'robin', own, by_name: own ? me : spouse, sealed: await sealRecord(key, record) });
    };
    server.names = [me, spouse];
    server.chat = { ...server.chat, partner_name: spouse };
    server.records = [];
    server.children = [{ username: 'kid', display_name: 'Maximiliana Josephine', birth_date: `2017${day(3).slice(4)}` }];
    await add('profile', { b: 'profile', wedding: WEDDING, firstDate: '2013-10-12', title: 'Our little corner of the world',
      birthdays: { robin: '1990-07-04', parent: '1988-11-23' },
      children: [{ name: 'Maximiliana Josephine', birthday: `2017${day(3).slice(4)}`, username: 'kid' }] }, true);
    await add('note', { b: 'note', text: long });
    await add('note', { b: 'note', text: long }, true);
    await add('day', { b: 'day', name: 'The weekend we first drove out to the lighthouse together', date: day(12), yearly: true });
    await add('prayer', { b: 'prayer', text: 'Wisdom and patience for the conversations with the school about next year, and peace whichever way it goes.', for: 'us' });
    await add('prayer', { b: 'prayer', text: 'Healing for Grandmother after the operation.', answeredAt: SEC - 86400, answer: 'She came home on Friday, walking on her own.' }, true);
    await add('idea', { b: 'idea', custom: 'Drive out to the observatory with blankets, hot chocolate and the good telescope' });
    await add('plan', { b: 'plan', day: day(4), time: '19:30', idea: 'stars', note: 'The sitter comes at half past six, so we can leave before the traffic builds up.' });
    await add('together', { b: 'together', day: day(-2), note: 'A long walk by the river and dinner at the little Italian place on the corner.' });
    await add('devotion', { b: 'devotion', day: day(0), done: true, answer: 'I felt most loved when you took over dinner without my asking, and when you prayed with me before the appointment.' });
    server.activity = ['page', 'note', 'devotion', 'heart'].map((what, i) => ({ who: 'robin', what, at: SEC - 60 * i }));
    const message = async (id: number, own: boolean, text: string) => ({ id, token: TOKEN, actor_type: 'users', actor_id: own ? 'parent' : 'robin',
      actor_display_name: own ? me : spouse, timestamp: SEC - 6000 + id * 60, message_type: 'comment', message: await sealMessage(key, { t: 'text', text }) });
    server.messages = [await message(1, false, long), await message(2, true, 'https://example.com/restaurants/reservations/confirmation/2026/anniversary-dinner-for-two?table=window'),
      await message(3, false, 'Yes!'), await message(4, true, long)];
    return server;
  }

  // Enlarged text is common on Android, and the narrowest phones are 320px wide.
  for (const [width, height, zoom] of [[360, 740, 1], [320, 640, 1], [360, 740, 1.3]]) {
    test(`no text is cut off or tiny at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      await open(page, await realLife());
      const beloved = page.getByTestId('beloved');
      const found: string[] = [];
      const look = async (where: string) => {
        await settle(page);
        await enlargeText(page, zoom);
        await page.waitForTimeout(100);
        found.push(...(await page.evaluate(findCutText)).map((f) => `${where}: ${f}`));
        await page.setViewportSize({ width, height: 2400 });
        await page.waitForTimeout(150);
        await shot(page, info, `real-${width}-${zoom * 100}-${where}`);
        await page.setViewportSize({ width, height });
      };
      for (const tab of ['home', 'days', 'today', 'notes', 'dates', 'justus', 'chat']) {
        await goBelovedTab(page, beloved, tab);
        if (tab === 'chat') await expect(beloved.getByText('Yes!')).toBeVisible();
        await look(tab);
      }
      await goBelovedTab(page, beloved, 'justus');
      await beloved.getByTestId('justus-plan-open').first().click();
      await expect(page.getByTestId('justus-plan-sheet')).toBeVisible();
      await look('plan-sheet');
      await page.getByTestId('justus-plan-sheet').getByRole('button', { name: 'Close' }).click();
      await beloved.getByTestId('beloved-settings-open').click();
      await expect(page.getByTestId('beloved-settings')).toBeVisible();
      await look('details');
      expect(found, found.join('\n')).toEqual([]);
    });
  }

  test('today strip, read markers and reading signals carry metadata only', async ({ page }, info) => {
    const { server, key } = await setup();
    server.activity = [
      { who: 'robin', what: 'page', at: SEC },
      { who: 'robin', what: 'note', at: SEC - 60 },
    ];
    server.records.push({ id: 'b'.repeat(32), kind: 'note', at: SEC - 3600, updated_at: SEC - 3600, by: 'parent', own: true,
      by_name: 'Parent', sealed: await sealRecord(key, { b: 'note', text: 'A note I wrote earlier' }) });
    const run = await open(page, server);

    const beloved = page.getByTestId('beloved');
    const home = beloved.getByTestId('beloved-home');
    const strip = home.getByTestId('beloved-today-strip');
    await expect(strip).toBeVisible();
    await expect(strip).toContainText('Today with Robin');
    await expect(strip.getByTestId('beloved-today-item')).toHaveCount(2);
    await expect(strip).toContainText('opened Beloved');
    await expect(strip).toContainText('read your love note');
    await check(page, info, run, 'beloved today strip', beloved);

    // A spouse's short note is there in full, and being shown signals once.
    await goBelovedTab(page, beloved, 'notes');
    const notes = beloved.getByTestId('beloved-notes');
    const spouseNote = notes.getByTestId('beloved-note').filter({ hasText: 'Thank you for the coffee' });
    await expect(spouseNote.getByTestId('beloved-read-more')).toHaveCount(0); // short: shown whole
    await expect(spouseNote).toContainText('Thank you for the coffee');
    await expect.poll(() => server.seen.filter((s) => s.what === 'note').length).toBe(1);
    // Our own note shows "Read" from the activity entry that came after it.
    const ownNote = notes.getByTestId('beloved-note').filter({ hasText: 'A note I wrote earlier' });
    await expect(ownNote.getByTestId('beloved-read')).toHaveText('Read');
    await check(page, info, run, 'beloved note read markers', beloved);

    // No reading signal or activity entry ever reached the sealed-record traffic.
    expect(server.sent.some((s) => s.path.includes('/seen') || s.path.includes('/activity') || s.path.includes('/prefs'))).toBe(false);
    done(run);
  });

  test('Just us: the private calendar, a plan and its reminders; sealed, generic outside its tab, gone on lock', async ({ page }, info) => {
    const { server, key } = await setup();
    const local = (offset: number) => {
      const d = new Date();
      d.setDate(d.getDate() + offset);
      return { key: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`, month: d.getMonth() };
    };
    const [today, earlier, later] = [local(0), local(-3), local(5)];
    const seeded = async (id: string, kind: string, record: object): Promise<SealedRow> => ({
      id, kind, at: SEC - 60, updated_at: SEC - 60, by: 'robin', own: false, by_name: 'Robin', sealed: await sealRecord(key, record),
    });
    // Robin marked a day three days ago and planned this evening; both arrived after the note.
    server.records.push(
      await seeded('e'.repeat(32), 'together', { b: 'together', day: earlier.key, note: 'A made-up note about a walk' }),
      await seeded('f'.repeat(32), 'plan', { b: 'plan', day: today.key, idea: 'hotel' }),
    );
    // The phone's alarm scheduler, as the Android app has it: every list the page asks for is kept here.
    await page.addInitScript(() => {
      const synced: unknown[] = [];
      (window as unknown as { __synced: unknown[] }).__synced = synced;
      window.__jarvisBelovedRemindersMock = {
        sync: async ({ reminders }) => {
          synced.push(reminders);
          return { scheduled: reminders.length };
        },
        clear: async () => ({ scheduled: 0 }),
      };
    });
    const run = await open(page, server);

    const beloved = page.getByTestId('beloved');
    const home = beloved.getByTestId('beloved-home');
    await expect(home).toBeVisible();
    // The home page previews nothing from the tab.
    for (const text of ['A made-up note', 'days since', 'Last time', 'Planned', 'A night away']) await expect(home.getByText(text)).toHaveCount(0);

    await goBelovedTab(page, beloved, 'justus');
    await expect(beloved.getByTestId('beloved-tab-justus')).toHaveText('Just us');
    const tab = beloved.getByTestId('beloved-justus');
    await expect(tab.getByTestId('justus-since-days')).toContainText('3 days since you last marked');
    await tab.getByTestId('justus-counts-toggle').click();
    await expect(tab.getByTestId('justus-counts')).toContainText('This year:');
    const calendar = tab.getByTestId('justus-calendar');
    // Today has Robin's plan; the marked day three days ago may be last month.
    await expect(calendar.locator(`[data-day="${today.key}"]`)).toHaveAttribute('data-planned', 'true');
    if (earlier.month !== new Date().getMonth()) await calendar.getByTestId('justus-prev').click();
    await expect(calendar.locator(`[data-day="${earlier.key}"]`)).toHaveAttribute('data-marked', 'true');
    await calendar.locator(`[data-day="${earlier.key}"]`).click();
    await expect(tab.getByTestId('justus-selected')).toContainText('A made-up note about a walk');
    await expect(tab.getByTestId('justus-selected')).toContainText('Robin marked it');
    // Robin's entry is Robin's: there is nothing to delete it with.
    await expect(tab.getByTestId('justus-entry-delete')).toHaveCount(0);
    const monthName = await calendar.getByTestId('justus-month').textContent();
    await calendar.getByTestId('justus-next').click();
    await expect(calendar.getByTestId('justus-month')).not.toHaveText(monthName ?? '');
    if (earlier.month === new Date().getMonth()) await calendar.getByTestId('justus-prev').click();
    await expect(calendar.locator(`[data-day="${today.key}"]`)).toBeVisible();
    await check(page, info, run, 'just us', beloved);

    // One tap for today, and a day can be marked more than once.
    await tab.getByTestId('justus-today').click();
    await expect(tab.getByTestId('justus-since-days')).toContainText('You marked a moment together today');
    await expect(tab.getByTestId('justus-today-count')).toHaveText('Today is marked');
    await expect(tab.getByTestId('justus-today')).toHaveText('Mark today again');
    await expect(tab.getByTestId('justus-today')).toBeEnabled();
    expect(JSON.parse(server.sent.find((s) => s.path.endsWith('/together'))!.body).notify).toBe(false);
    await tab.getByTestId('justus-today').click();
    await expect(tab.getByTestId('justus-today-count')).toHaveText('Today is marked 2 times');
    const todayCell = calendar.locator(`[data-day="${today.key}"]`);
    await expect(todayCell).toHaveAttribute('data-marks', '2');
    await expect(todayCell.getByTestId('justus-day-marks')).toHaveText('2');
    await expect(todayCell).toHaveAttribute('aria-label', /marked 2 times/);
    // Opening the day lists each mark, and each is edited and removed on its own.
    await todayCell.click();
    const selected = tab.getByTestId('justus-selected');
    await expect(selected.getByTestId('justus-selected-count')).toContainText('marked 2 times');
    const entries = selected.getByTestId('justus-entry');
    await expect(entries).toHaveCount(2);
    await check(page, info, run, 'just us two marks', beloved);
    await entries.nth(1).getByTestId('justus-entry-edit').click();
    await entries.nth(1).getByTestId('justus-entry-note').fill('An invented afternoon note');
    await entries.nth(1).getByTestId('justus-entry-save').click();
    await expect(entries.nth(1)).toContainText('An invented afternoon note');
    await expect(entries.nth(0)).not.toContainText('An invented afternoon note');
    expect(server.records.filter((r) => r.kind === 'together' && r.own)).toHaveLength(2);
    await entries.nth(0).getByTestId('justus-entry-delete').click();
    await expect(entries).toHaveCount(1);
    await expect(entries.nth(0)).toContainText('An invented afternoon note');
    await expect(tab.getByTestId('justus-since-days')).toContainText('You marked a moment together today');
    // Remove the last one too, then mark it again with a private note.
    await entries.nth(0).getByTestId('justus-entry-delete').click();
    await expect(tab.getByTestId('justus-since-days')).toContainText('3 days since you last marked');
    await selected.getByTestId('justus-note').fill('Our quiet evening by the fire');
    await selected.getByTestId('justus-mark').click();
    await expect(selected).toContainText('Our quiet evening by the fire');
    await expect(tab.getByTestId('justus-since-days')).toContainText('You marked a moment together today');

    // Robin's plan for today: either of them can mark it done.
    const robinsPlan = tab.getByTestId('justus-plan').filter({ hasText: 'A night away at a hotel' });
    await expect(robinsPlan).toContainText('Robin planned it');
    await robinsPlan.getByTestId('justus-plan-done').click();
    await expect(robinsPlan).toHaveCount(0);

    // Plan an evening: Robin is told only that something is waiting.
    // The form now lives in a sheet (fault 13): open it with the one button.
    await tab.getByTestId('justus-plan-open').click();
    const form = page.getByTestId('justus-plan-sheet');
    await form.getByTestId('justus-plan-day').fill(later.key);
    await form.getByTestId('justus-plan-time').fill('19:30');
    await form.getByTestId('justus-idea').filter({ hasText: 'Candlelit dinner at home' }).click();
    await form.getByTestId('justus-plan-note').fill('Book the sitter early');
    await check(page, info, run, 'just us plan form', beloved);
    await form.getByTestId('justus-plan-add').click();
    const mine = tab.getByTestId('justus-plan').filter({ hasText: 'Candlelit dinner at home' });
    await expect(mine).toContainText('at 19:30');
    await expect(mine).toContainText('Book the sitter early');
    // Not until the day comes.
    await expect(mine.getByTestId('justus-plan-done')).toBeDisabled();
    expect(JSON.parse(server.sent.filter((s) => s.path.endsWith('/plan')).at(-1)!.body).notify).toBe(true);

    // This phone's gentle reminder, off by default.
    const nudge = tab.getByTestId('justus-nudge');
    await expect(nudge).toHaveValue('0');
    await nudge.selectOption('7');
    await check(page, info, run, 'just us planned and reminder', beloved);
    type Synced = Array<{ id: number; at: number; title: string; body: string }>;
    const lastSync = async () => ((await page.evaluate(() => (window as unknown as { __synced: Synced[] }).__synced)).at(-1) ?? []);
    await expect.poll(async () => (await lastSync()).filter((r) => r.body === 'A little reminder for the two of you.').length).toBe(2);
    // Every reminder the phone holds is generic: no tab, no idea, no note, no word that says what it is.
    const reminderText = JSON.stringify(await lastSync());
    for (const word of [/intima/i, /\bsex/i, /night/i, /together/i, /\bbed\b/i, /romanc/i, /candle/i, /hotel/i, /sitter/i, /fire/i, /just us/i]) {
      expect(reminderText).not.toMatch(word);
    }

    // Cancel it.
    await mine.getByTestId('justus-plan-cancel').click();
    await expect(mine).toHaveCount(0);
    expect(server.records.filter((r) => r.kind === 'plan' && r.own)).toEqual([]);

    // The server only received sealed records: nothing typed or picked, and no revealing word, in what was sent.
    expect(server.sent.length).toBeGreaterThanOrEqual(6);
    const bodies = JSON.stringify(server.sent.map((s) => s.body));
    for (const secret of ['Our quiet evening', 'by the fire', 'Book the sitter', 'sitter', '19:30', 'candles', 'Candlelit', 'hotel', later.key, today.key,
      earlier.key, 'together', 'night', 'intima', 'Just us', 'invented afternoon']) {
      expect(bodies, secret).not.toContain(secret);
    }
    for (const s of server.sent.filter((x) => x.method !== 'DELETE')) expect(JSON.parse(s.body).sealed).toContain('```jarvis-envelope');
    // And the records open with the chat's key to exactly what was written.
    const marked = server.records.filter((r) => r.kind === 'together' && r.own);
    expect(await openRecord(key, marked[0].sealed)).toEqual({ b: 'together', day: today.key, note: 'Our quiet evening by the fire' });
    const finished = server.records.find((r) => r.id === 'f'.repeat(32))!;
    expect(await openRecord(key, finished.sealed)).toMatchObject({ b: 'plan', day: today.key, idea: 'hotel', doneAt: expect.any(Number) });

    // A lock takes it all away.
    await page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await expect(page.getByTestId('private-lock')).toBeVisible();
    await expect(page.getByTestId('beloved')).toHaveCount(0);
    for (const text of ['Our quiet evening', 'A made-up note', 'Just us', 'days since']) await expect(page.getByText(text)).toHaveCount(0);
    done(run);
  });

  // Beloved is a standalone parents-only page: outsiders see it refused and the
  // app never asks the server for Beloved data.
  const outsiders: Array<[string, Record<string, unknown>]> = [
    ['an administrator who is not a parent', { id: 9, username: 'admin', display_name: 'Admin', full_name: 'Admin', role: 'admin',
      is_admin: true, family_role: 'other', is_minor: false }],
    ['a teen', { id: 10, username: 'teen', display_name: 'Teen', full_name: 'Teen', role: 'user', is_admin: false, family_role: 'teen', is_minor: true }],
    ['a child', { id: 11, username: 'kid', display_name: 'Kid', full_name: 'Kid', role: 'user', is_admin: false, family_role: 'child', is_minor: true }],
  ];
  for (const [who, me] of outsiders) {
    test(`never shows Beloved to ${who}`, async ({ page }) => {
      const { server } = await setup();
      const run = await open(page, server, me, false);
      await expect(page.getByTestId('access-refused')).toBeVisible();
      await expect(page.getByTestId('beloved')).toHaveCount(0);
      // Not even asked for: nothing about it reaches the server either.
      expect(server.belovedCalls).toBe(0);
      done(run);
    });
  }

  test("children's birthdays, the weather for a stargazing night, and nothing under the phone's nav bar", async ({ page }, info) => {
    const { server, key } = await setup();
    const local = (offset: number) => {
      const d = new Date();
      d.setDate(d.getDate() + offset);
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    };
    // Turning 9 the day after tomorrow, inside the week the forecast covers.
    const soon = local(2);
    const nineYearsAgo = `${Number(soon.slice(0, 4)) - 9}${soon.slice(4)}`;
    server.children = [
      { username: 'kidsky', display_name: 'Sky', birth_date: nineYearsAgo },
      { username: 'kidjamie', display_name: 'Jamie', birth_date: null },
    ];
    // The Android app's edge-to-edge insets, as Capacitor's SystemBars injects them (env() reads 0 there).
    const NAV_BAR = 48;
    const run = await open(page, server);
    // Capacitor sets them on the page once it has loaded.
    await page.evaluate((px) => document.documentElement.style.setProperty('--safe-area-inset-bottom', `${px}px`), NAV_BAR);
    const beloved = page.getByTestId('beloved');
    await expect(beloved.getByTestId('beloved-home')).toBeVisible();

    // Our details: the family's children are offered, Sky with the birth date Jarvis has.
    await beloved.getByTestId('beloved-settings-open').click();
    const sheet = page.getByTestId('beloved-settings');
    const kids = sheet.getByTestId('beloved-children');
    await expect(kids.getByTestId('beloved-child-from-family')).toHaveText(['Sky', 'Jamie']);
    await kids.getByTestId('beloved-child-from-family').filter({ hasText: 'Sky' }).click();
    await expect(kids.getByTestId('beloved-child-birthday').first()).toHaveValue(nineYearsAgo);
    await kids.getByTestId('beloved-child-from-family').filter({ hasText: 'Jamie' }).click();
    await expect(kids.getByTestId('beloved-child-from-family')).toHaveCount(0);
    await expect(kids.getByTestId('beloved-child-incomplete')).toHaveText('Add the birthday to keep this one.');
    await kids.getByTestId('beloved-child-birthday').nth(1).fill('2019-02-28');
    await expect(kids.getByTestId('beloved-child-incomplete')).toHaveCount(0);
    await kids.getByTestId('beloved-child-add').click();
    await kids.getByTestId('beloved-child-name').nth(2).fill('A made-up godchild');
    await kids.getByTestId('beloved-child-birthday').nth(2).fill('2021-06-15');

    // The Save button sits clear of the nav bar the phone draws over the page.
    const save = sheet.getByTestId('beloved-settings-save');
    await save.scrollIntoViewIfNeeded();
    const box = await save.boundingBox();
    const viewport = page.viewportSize();
    expect(box && viewport && box.y + box.height <= viewport.height - NAV_BAR, 'Save is under the nav bar').toBeTruthy();
    await check(page, info, run, 'beloved children birthdays', sheet);
    await save.click();
    await expect(sheet).toHaveCount(0);

    // Sealed: the server got no names or dates, and the sealed profile holds all three.
    const put = server.sent.filter((s) => s.path.includes('/profile')).at(-1);
    expect(put).toBeTruthy();
    for (const plain of ['Sky', 'Jamie', 'godchild', '2019-02-28']) expect(put?.body).not.toContain(plain);
    const profile = server.records.find((r) => r.kind === 'profile') as SealedRow;
    const opened = await openRecord(key, profile.sealed) as { children?: Array<{ name: string; birthday: string }> };
    expect(opened.children?.map((c) => c.name)).toEqual(['Sky', 'Jamie', 'A made-up godchild']);

    // Special days: Sky turns 9 in two days, with that day's weather beside it.
    await goBelovedTab(page, beloved, 'days');
    // The days list refetches after the profile save; wait for Sky's day to appear.
    const sky = beloved.getByTestId('beloved-day').filter({ hasText: "Sky's 9th birthday" });
    await expect(sky).toBeVisible({ timeout: 10_000 });
    await expect(sky).toContainText('In 2 days');
    await expect(sky.getByTestId('beloved-weather')).toHaveAttribute('aria-label', /^Rain, high 72°F, low 49°F$/);
    await expect(beloved.getByTestId('beloved-day').filter({ hasText: /^.*Jamie's \d+\w\w birthday/ })).toHaveCount(1);
    await check(page, info, run, 'beloved days with children', beloved);

    // Just us: picking stargazing two nights out shows that night is cloudy, and the moon.
    // The plan form lives in a sheet now (fault 13): open it with the one button.
    await goBelovedTab(page, beloved, 'justus');
    const tab = beloved.getByTestId('beloved-justus');
    // Wait for the plan button to appear (in empty state or in Planned header).
    await expect(tab.getByTestId('justus-plan-open').first()).toBeVisible({ timeout: 10_000 });
    await tab.getByTestId('justus-plan-open').first().click();
    const plan = page.getByTestId('justus-plan-sheet');
    await plan.getByTestId('justus-plan-day').fill(soon);
    await plan.getByTestId('justus-idea').filter({ hasText: 'Stargazing' }).click();
    const preview = plan.getByTestId('justus-plan-weather');
    await expect(preview.getByTestId('beloved-weather-day')).toContainText('Rain');
    const night = preview.getByTestId('beloved-weather-night');
    await expect(night).toHaveAttribute('data-look', 'cloudy');
    await expect(night).toContainText('Overnight 90% cloud');
    await expect(night.getByTestId('beloved-weather-moon')).toContainText(/(moon|crescent|quarter|gibbous)\b.*% lit/i);
    await plan.getByTestId('justus-plan-add').click();
    const planned = tab.getByTestId('justus-plan').filter({ hasText: 'Stargazing' });
    await expect(planned.getByTestId('beloved-weather-night')).toContainText('Overnight 90% cloud');
    // Tomorrow is the clearest night left in the forecast but one: 40% is "some clouds".
    await tab.getByTestId('justus-plan-open').click();
    const sheet2 = page.getByTestId('justus-plan-sheet');
    await sheet2.getByTestId('justus-plan-day').fill(local(1));
    await expect(sheet2.getByTestId('justus-plan-weather').getByTestId('beloved-weather-night')).toHaveAttribute('data-look', 'some-cloud');
    // Past the week the forecast covers, only the moon.
    await sheet2.getByTestId('justus-plan-day').fill(local(20));
    const far = sheet2.getByTestId('justus-plan-weather');
    await expect(far.getByTestId('beloved-weather-day')).toHaveCount(0);
    await expect(far.getByTestId('beloved-weather-moon')).toBeVisible();
    await expect(far.getByTestId('beloved-weather-night')).not.toContainText('cloud');
    await sheet2.getByRole('button', { name: 'Close' }).click();
    await expect(page.getByTestId('justus-plan-sheet')).toHaveCount(0);
    await check(page, info, run, 'beloved just us stargazing weather', tab);

    // The end of the Beloved page scrolls clear of the nav bar too.
    // Scrolled to the end, as a thumb would: the card may already be "in view" behind the bar.
    const last = tab.getByTestId('justus-reminder');
    await last.evaluate((el) => {
      let box: HTMLElement | null = el.parentElement;
      while (box && getComputedStyle(box).overflowY !== 'auto') box = box.parentElement;
      box?.scrollTo({ top: box.scrollHeight, behavior: 'instant' });
    });
    const end = await last.boundingBox();
    expect(end && viewport && end.y + end.height <= viewport.height - NAV_BAR, 'the last card is under the nav bar').toBeTruthy();
    done(run);
  });

  test("'Thinking of you' stays in reach on a small phone and sends once per press", async ({ page }, info) => {
    const { server } = await setup();
    // The smallest phone in the brief: the main action must sit above the fold.
    await page.setViewportSize({ width: 375, height: 667 });
    const run = await open(page, server);
    const beloved = page.getByTestId('beloved');
    await expect(beloved.getByTestId('beloved-home')).toBeVisible();
    const heart = beloved.getByTestId('beloved-heart');
    const viewport = page.viewportSize() as { width: number; height: number };
    // In view without scrolling: the whole button is above the fold.
    const box = await heart.boundingBox();
    expect(box && box.y >= 0 && box.y + box.height <= viewport.height, 'the heart is under the fold at 375x667').toBeTruthy();
    const sentHearts = () => server.sent.filter((s) => s.path.endsWith('/heart')).length;
    // Tap: one press, one heart, and a clear sent state.
    await heart.click();
    await expect.poll(sentHearts).toBe(1);
    await expect(heart).toContainText('Sent with love');
    // Hold: press, let the glow grow, release - one heart, not two.
    await expect(heart).toContainText('Thinking of you', { timeout: 6000 });
    const held = await heart.boundingBox();
    expect(held).toBeTruthy();
    await page.mouse.move(held!.x + held!.width / 2, held!.y + held!.height / 2);
    await page.mouse.down();
    await page.waitForTimeout(600);
    await page.mouse.up();
    await expect.poll(sentHearts).toBe(2);
    // Keyboard: Enter, then Space - one heart each.
    await expect(heart).toContainText('Thinking of you', { timeout: 6000 });
    await heart.focus();
    await page.keyboard.press('Enter');
    await expect.poll(sentHearts).toBe(3);
    await expect(heart).toContainText('Thinking of you', { timeout: 6000 });
    await heart.focus();
    await page.keyboard.press(' ');
    await expect.poll(sentHearts).toBe(4);
    await check(page, info, run, 'beloved heart on a small phone', beloved);
    done(run);
  });

  test('never shows Beloved to an administrator father who is not one of the couple, even with the chat unlocked', async ({ page }) => {
    const { server } = await setup();
    // This father is not in the couple's chat, so there is no beloved chat for him.
    server.chat = { ...server.chat, beloved: false };
    const run = await open(page, server, { id: 12, username: 'otherdad', display_name: 'Other Dad', full_name: 'Other Dad', role: 'admin',
      is_admin: true, family_role: 'father', is_minor: false }, false);
    await expect(page.getByTestId('access-refused')).toBeVisible();
    await expect(page.getByTestId('beloved')).toHaveCount(0);
    expect(server.belovedCalls).toBe(0);
    done(run);
  });

  test('confirmations never overlap controls and never stack', async ({ page }, info) => {
    const { server } = await setup();
    const run = await open(page, server);

    const beloved = page.getByTestId('beloved');
    const confirm = beloved.getByTestId('beloved-confirm');
    // It has a place of its own: neither the page nor a button lies under or over it.
    const overlap = () => page.evaluate(() => {
      const c = document.querySelector('[data-testid="beloved-confirm"]')!.getBoundingClientRect();
      if (c.height < 20) return ['not shown'];
      const scroller = document.querySelector('[data-testid="beloved-home"], [data-testid="beloved-dates"]')!.closest('.overflow-y-auto')!.getBoundingClientRect();
      const nav = [...document.querySelectorAll('[data-testid="beloved"] nav button, [data-testid="beloved-back"]')]
        .map((el) => [el.textContent, el.getBoundingClientRect()] as const)
        .filter(([, b]) => b.width > 0 && b.left < c.right && b.right > c.left && b.top < c.bottom - 1 && b.bottom > c.top + 1)
        .map(([text]) => String(text));
      return scroller.bottom > c.top + 1 ? ['the page', ...nav] : nav;
    });

    // Surprise us: a mood, a turn of the card, an idea that fits the card.
    await goBelovedTab(page, beloved, 'dates');
    const card = beloved.getByTestId('beloved-surprise');
    await card.getByTestId('beloved-surprise-mood-outdoors').click();
    await card.getByTestId('beloved-surprise-shuffle').click();
    const first = await card.getByTestId('beloved-surprise-title').textContent();
    await card.getByTestId('beloved-surprise-shuffle').click();
    await expect(card.getByTestId('beloved-surprise-title')).not.toHaveText(first!);
    await page.waitForTimeout(700);
    await check(page, info, run, 'beloved surprise us', beloved);
    await card.getByTestId('beloved-surprise-suggest').click();
    await expect(confirm).toContainText('Suggested');
    expect(await overlap()).toEqual([]);
    // The same words again replace themselves instead of piling up.
    await beloved.getByTestId('beloved-idea-suggest').first().click();
    await expect(confirm.getByRole('status')).toHaveCount(1);
    await check(page, info, run, 'beloved confirmations no overlap or stack', beloved);
    done(run);
  });
});
