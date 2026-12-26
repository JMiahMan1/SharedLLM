import { test, expect as baseExpect, type Locator, type Page, type Route, type TestInfo } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockBelovedShell } from '../fixtures/belovedMocks';
import { mockFamilyPages, CONVERSATIONS } from '../fixtures/familyPagesMocks';
import { MIDDAY_ZONE } from '../fixtures/midday';
import { screenFindings, settle, shot, quietHotReload, type Allowed } from '../fixtures/pageAudit';
import JSZip from 'jszip';
import { deriveKey, encryptBytes, encryptVideo, makeVerifier, openMessage, openRecord, randomBytes, sealMessage, sealRecord, toBase64, PBKDF2_ITERATIONS, type PrivatePayload } from '../../src/lib/privateChatCrypto';
import { fakeJpeg } from '../../src/test/fakes/fakeJpeg';
import { fakeGif } from '../../src/test/fakes/fakeGif';
import { TINY_WEBM_BASE64 } from '../fixtures/tinyVideo';

const expect = baseExpect.configure({ timeout: 20_000 });

/**
 * The parents' private chat on every form factor: starting one (the create
 * sheet), the lock screen, a wrong password, the unlocked chat with an
 * encrypted photo and the Nudge, the photo viewer, locking again when the
 * app goes to the background, changing the password, and the phone-lock
 * unlock (with a stand-in for the Android plugin). Every screen gets the shared audit (nothing past
 * its card or dialog, no clipped text, nothing off the screen, 44px targets on
 * phones). Hermetic: the server is mocked, the ciphertext is real.
 */

const PASSWORD = 'a long shared sentence';
const TOKEN = 'roomprivate1';
const SEC = Math.floor(Date.now() / 1000);
/** A real two-frame animated GIF, 2x2 (what a keyboard's GIF is, only smaller). */
const GIF = Buffer.from('R0lGODlhAgACAPAAAP8AAAAA/yH/C05FVFNDQVBFMi4wAwEAAAAh+QQACgAAACwAAAAAAgACAAACAoRRACH5BAAKAAAALAAAAAACAAIAgAAA/wAAAAIChFEAOw==', 'base64');
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');

interface Run { mocks: HomeMocks; errors: string[]; found: string[] }

interface Server {
  chats: Array<Record<string, unknown>>;
  changes?: Array<Record<string, unknown>>;
  uploads?: Buffer[];
  messages: Array<Record<string, unknown>>;
  blobs: Record<string, Buffer>;
  posted: string[];
  /** Talk calls that named the private chat: there must be none, its messages are the gateway's. */
  talk?: string[];
  /** Read markers this device moved, and messages it deleted. */
  read?: number;
  deleted?: number[];
  created: Array<Record<string, unknown>>;
  nudges: number;
  /** Pictures added straight to the gallery: sealed entries, never Talk messages. */
  entries?: Array<{ id: string; at: number; own: boolean; by_name: string; sealed: string }>;
  /** Sealed edits and reactions per message, as the gateway lists them to this parent. */
  marks?: Mark[];
  /** What this device sent: sealed reactions and edits, and the reaction ids it marked seen. */
  reacted?: string[];
  edited?: string[];
  seen?: string[];
  /** The blob ids each sent message said it is made of, and the blobs this device deleted. */
  messageBlobs?: string[][];
  blobsDeleted?: string[];
  /** Link previews the server would make, by address, and the addresses this device asked about. */
  previews?: Record<string, Record<string, unknown>>;
  previewAsks?: string[];
  /** My reply reminder switch as the server keeps it, the values this device set, and the bits it sent. */
  reminders?: boolean;
  reminderPuts?: boolean[];
  flags?: Array<Record<string, unknown>>;
}

interface Mark {
  message_id: number;
  edit: { at: number; by: string; own: boolean; sealed: string } | null;
  reactions: Array<{ id: string; by: string; by_name: string; own: boolean; at: number; seen: boolean; sealed: string }>;
}

async function serve(page: Page, server: Server): Promise<void> {
  await page.route(/\/api\/(private-chat\/|communication\/talk\/(conversations|messages|read)(\?|$|\/))/, async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    if (p === '/api/private-chat/status') {
      return route.fulfill({ json: { eligible: true, reason: null, chats: server.chats, min_iterations: PBKDF2_ITERATIONS,
        partners: [{ username: 'robin', display_name: 'Robin' }] } });
    }
    if (p === '/api/private-chat/chats' && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>;
      server.created.push(body);
      const chat = { token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin', created_by: 'parent',
        created_at: SEC, version: 2, kdf: { name: 'PBKDF2-SHA256', ...(body.kdf as object) }, wrapped_key: body.wrapped_key, verifier: body.verifier };
      server.chats.push(chat);
      return route.fulfill({ json: chat });
    }
    if (p === `/api/private-chat/chats/${TOKEN}` && req.method() === 'GET') {
      return route.fulfill({ json: server.chats[0] });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/password` && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>;
      (server.changes ??= []).push(body);
      const kdf = body.kdf as Record<string, unknown>;
      server.chats[0] = { ...server.chats[0], version: 2, kdf: { name: 'PBKDF2-SHA256', ...kdf }, wrapped_key: body.wrapped_key };
      return route.fulfill({ json: { ...server.chats[0], notified: ['robin'] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/blobs` && req.method() === 'POST') {
      const body = req.postDataBuffer() ?? Buffer.alloc(0);
      (server.uploads ??= []).push(body);
      const id = (server.uploads.length).toString(16).padStart(32, '0');
      server.blobs[id] = body;
      return route.fulfill({ json: { id, size: body.length } });
    }
    const blob = /^\/api\/private-chat\/chats\/[^/]+\/blobs\/([0-9a-f]+)$/.exec(p);
    if (blob && req.method() === 'DELETE') {
      (server.blobsDeleted ??= []).push(blob[1]);
      delete server.blobs[blob[1]];
      return route.fulfill({ json: { deleted: blob[1] } });
    }
    if (blob && !server.blobs[blob[1]]) {
      return route.fulfill({ status: 404, json: { detail: 'No such picture.' } });
    }
    if (blob) {
      return route.fulfill({ body: server.blobs[blob[1]], contentType: 'application/octet-stream', headers: { 'cache-control': 'no-store' } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/gallery` && req.method() === 'GET') {
      return route.fulfill({ json: { entries: server.entries ?? [] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/gallery` && req.method() === 'POST') {
      const sealed = String((req.postDataJSON() as { sealed?: string }).sealed);
      const entries = (server.entries ??= []);
      const id = (entries.length + 1).toString(16).padStart(32, 'e');
      entries.push({ id, at: Math.floor(Date.now() / 1000), own: true, by_name: 'Parent', sealed });
      return route.fulfill({ json: { id, at: Math.floor(Date.now() / 1000) } });
    }
    const entry = /^\/api\/private-chat\/chats\/[^/]+\/gallery\/([0-9a-f]+)$/.exec(p);
    if (entry && req.method() === 'DELETE') {
      server.entries = (server.entries ?? []).filter((e) => e.id !== entry[1]);
      return route.fulfill({ json: { deleted: entry[1] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/marks` && req.method() === 'GET') {
      return route.fulfill({ json: { marks: server.marks ?? [] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/marks/seen` && req.method() === 'POST') {
      const ids = (req.postDataJSON() as { ids: string[] }).ids;
      (server.seen ??= []).push(...ids);
      for (const mark of server.marks ?? []) for (const r of mark.reactions) if (ids.includes(r.id)) r.seen = true;
      return route.fulfill({ json: { seen: ids } });
    }
    const markOf = (id: number): Mark => {
      const marks = (server.marks ??= []);
      let mark = marks.find((m) => m.message_id === id);
      if (!mark) {
        mark = { message_id: id, edit: null, reactions: [] };
        marks.push(mark);
      }
      return mark;
    };
    const edit = new RegExp(`^/api/private-chat/chats/${TOKEN}/messages/(\\d+)/edit$`).exec(p);
    if (edit && req.method() === 'PUT') {
      const sealed = String((req.postDataJSON() as { sealed?: string }).sealed);
      (server.edited ??= []).push(sealed);
      const mark = markOf(Number(edit[1]));
      mark.edit = { at: Math.floor(Date.now() / 1000), by: 'parent', own: true, sealed };
      return route.fulfill({ json: mark });
    }
    const reactions = new RegExp(`^/api/private-chat/chats/${TOKEN}/messages/(\\d+)/reactions(?:/([0-9a-f]{32}))?$`).exec(p);
    if (reactions && req.method() === 'POST') {
      const sealed = String((req.postDataJSON() as { sealed?: string }).sealed);
      (server.reacted ??= []).push(sealed);
      const mark = markOf(Number(reactions[1]));
      const id = (server.reacted.length).toString(16).padStart(32, 'a');
      mark.reactions.push({ id, by: 'parent', by_name: 'Parent', own: true, at: Math.floor(Date.now() / 1000), seen: true, sealed });
      return route.fulfill({ json: { ...mark, reaction_id: id, notified: true } });
    }
    if (reactions?.[2] && req.method() === 'DELETE') {
      const mark = markOf(Number(reactions[1]));
      mark.reactions = mark.reactions.filter((r) => r.id !== reactions[2]);
      return route.fulfill({ json: mark });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/link-preview` && req.method() === 'POST') {
      const asked = String((req.postDataJSON() as { url?: string }).url);
      (server.previewAsks ??= []).push(asked);
      const made = server.previews?.[asked];
      // As slow as a real page, so the loading line is seen.
      await new Promise((r) => setTimeout(r, 400));
      return made ? route.fulfill({ json: made }) : route.fulfill({ status: 502, json: { detail: 'The page could not be read.' } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/reminders`) {
      if (req.method() === 'PUT') {
        const enabled = (req.postDataJSON() as { enabled: boolean }).enabled;
        (server.reminderPuts ??= []).push(enabled);
        server.reminders = enabled;
      }
      return route.fulfill({ json: { enabled: server.reminders ?? true, available: true, delay_s: 21600, question_delay_s: 7200,
        quiet: '21:30-07:30', daily_max: 2 } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/expects-reply` && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>;
      (server.flags ??= []).push(body);
      return route.fulfill({ json: body });
    }
    if (/\/nudge$/.test(p)) {
      server.nudges += 1;
      return route.fulfill({ json: { nudged: ['robin'], next_in: 300 } });
    }
    if (p === '/api/communication/talk/conversations') {
      const own = server.chats.length
        ? [{ token: TOKEN, display_name: 'Private chat', type: 2, private: true, last_message: 'Encrypted message',
          last_message_actor: 'Parent', last_message_actor_id: 'parent', last_message_timestamp: SEC - 30, last_activity: SEC - 30,
          unread_messages: 0, last_common_read: 2, last_read: 3, can_moderate: true, storage: 'store' }]
        : [];
      return route.fulfill({ json: { status: 'SUCCESS', detail: { conversations: [...own, ...CONVERSATIONS] } } });
    }
    // The private chat's messages are the gateway's own (never Talk's): read, sent, waited for and deleted there.
    if (p === `/api/private-chat/chats/${TOKEN}/messages` && req.method() === 'GET') {
      return route.fulfill({ json: { status: 'SUCCESS', source: 'store', detail: { messages: server.messages } } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/messages/wait`) {
      const after = Number(url.searchParams.get('last_id')) || 0;
      const newer = server.messages.filter((m) => Number(m.id) > after);
      if (!newer.length) await new Promise((r) => setTimeout(r, 1500));
      return route.fulfill({ json: { status: 'SUCCESS', source: 'store', detail: { messages: newer } } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/messages` && req.method() === 'POST') {
      const body = req.postDataJSON() as { sealed?: string; blobs?: string[] };
      const posted = String(body.sealed);
      server.posted.push(posted);
      (server.messageBlobs ??= []).push(body.blobs ?? []);
      // Like the gateway: what was sent is in the thread on the next read, with the next id.
      const nextId = Math.max(0, ...server.messages.map((m) => Number(m.id) || 0)) + 1;
      const message = { id: nextId, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent',
        timestamp: Math.floor(Date.now() / 1000), message_type: 'comment', message: posted, deleted: false };
      server.messages.push(message);
      return route.fulfill({ json: { status: 'SUCCESS', message: 'Sent.', source: 'store', detail: { message } } });
    }
    const removed = new RegExp(`^/api/private-chat/chats/${TOKEN}/messages/(\\d+)$`).exec(p);
    if (removed && req.method() === 'DELETE') {
      const id = Number(removed[1]);
      server.deleted = [...(server.deleted ?? []), id];
      server.messages = server.messages.map((m) => (Number(m.id) === id ? { ...m, deleted: true, message: '', message_type: 'comment_deleted' } : m));
      return route.fulfill({ json: { status: 'SUCCESS', message: 'Message deleted.', source: 'store', detail: { deleted: id } } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/read` && req.method() === 'POST') {
      server.read = Math.max(0, ...server.messages.map((m) => Number(m.id) || 0));
      return route.fulfill({ json: { status: 'SUCCESS', source: 'store', detail: { token: TOKEN, last_read: server.read, unread_messages: 0 } } });
    }
    if (/^\/api\/communication\/talk\/messages/.test(p) && (url.searchParams.get('token') === TOKEN || req.postData()?.includes(TOKEN))) {
      server.talk = [...(server.talk ?? []), `${req.method()} ${p}`];
      return route.fulfill({ status: 500, json: { detail: 'The private chat must not go through Talk' } });
    }
    return route.fallback();
  });
}

type Entry = NonNullable<Server['entries']>[number];

/** The gallery's sealed entries, opened and sorted by kind: pictures added straight to it, membership, the opt-in start. */
async function galleryRecords(key: CryptoKey, server: Server): Promise<{ added: Entry[]; marks: Array<Entry & { payload: PrivatePayload }>; starts: Entry[] }> {
  const out: { added: Entry[]; marks: Array<Entry & { payload: PrivatePayload }>; starts: Entry[] } = { added: [], marks: [], starts: [] };
  for (const e of server.entries ?? []) {
    const payload = await openMessage(key, e.sealed);
    if (payload?.t === 'added') out.added.push(e);
    else if (payload?.t === 'gallery') out.marks.push({ ...e, payload });
    else if (payload?.t === 'gallery_start') out.starts.push(e);
  }
  return out;
}

/** A chat as the first version made it (the one already in use): its key is the password's. */
async function v1Chat(password: string): Promise<{ key: CryptoKey; salt: string; iterations: number; verifier: { iv: string; ct: string } }> {
  const kdf = { salt: toBase64(randomBytes(16)), iterations: PBKDF2_ITERATIONS };
  const key = await deriveKey(password, kdf);
  return { key, ...kdf, verifier: await makeVerifier(key) };
}

async function v1Server(): Promise<{ server: Server; key: CryptoKey }> {
  const secrets = await v1Chat(PASSWORD);
  const server: Server = {
    chats: [{ token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin', created_by: 'robin', created_at: SEC - 86400,
      version: 1, kdf: { name: 'PBKDF2-SHA256', salt: secrets.salt, iterations: secrets.iterations }, verifier: secrets.verifier }],
    messages: [{ id: 1, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 600,
      message_type: 'comment', message: await sealMessage(secrets.key, { t: 'text', text: 'Sent before any change' }) }],
    blobs: {}, posted: [], created: [], nudges: 0, changes: [],
  };
  return { server, key: secrets.key };
}

/** A real JPEG thumbnail, drawn by the page's own canvas (as the server's would look: about 480 wide). */
async function thumbnail(page: Page): Promise<string> {
  return page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 480;
    canvas.height = 252;
    const g = canvas.getContext('2d')!;
    const sky = g.createLinearGradient(0, 0, 0, 252);
    sky.addColorStop(0, '#f59e0b');
    sky.addColorStop(1, '#7c3aed');
    g.fillStyle = sky;
    g.fillRect(0, 0, 480, 252);
    g.fillStyle = '#0f172a';
    g.beginPath();
    g.moveTo(0, 200);
    g.lineTo(140, 110);
    g.lineTo(260, 190);
    g.lineTo(360, 120);
    g.lineTo(480, 200);
    g.lineTo(480, 252);
    g.lineTo(0, 252);
    g.fill();
    return canvas.toDataURL('image/jpeg', 0.8);
  });
}

/** Half a second of silence as a WAV file. */
function silentWav(): Buffer {
  const rate = 8000;
  const samples = rate / 2;
  const out = Buffer.alloc(44 + samples);
  out.write('RIFF', 0);
  out.writeUInt32LE(36 + samples, 4);
  out.write('WAVEfmt ', 8);
  out.writeUInt32LE(16, 16);
  out.writeUInt16LE(1, 20);
  out.writeUInt16LE(1, 22);
  out.writeUInt32LE(rate, 24);
  out.writeUInt32LE(rate, 28);
  out.writeUInt16LE(1, 32);
  out.writeUInt16LE(8, 34);
  out.write('data', 36);
  out.writeUInt32LE(samples, 40);
  out.fill(128, 44);
  return out;
}

async function unlockWith(page: Page, password: string): Promise<void> {
  await page.getByTestId('private-password').fill(password);
  await page.getByTestId('private-unlock').click();
}

async function open(page: Page, server: Server): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  await serve(page, server);
  await mockBelovedShell(page, TOKEN);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  // Private chat is now at /beloved (the couple's standalone page), not inside Family.
  await page.goto('/beloved?section=chat');
  // With no chat yet the page offers to make one instead.
  await expect(page.getByTestId(server.chats.length ? 'private-lock' : 'new-private-chat')).toBeVisible();
  return { mocks, errors, found: [] };
}

async function check(page: Page, info: TestInfo, run: Run, where: string, scope: Locator, allowed: Allowed[] = []): Promise<void> {
  await settle(page);
  run.found.push(...await screenFindings(page, scope, where, allowed));
  await shot(page, info, where.replace(/\W+/g, '-'));
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

/**
 * The CI job that checks layout against the production build (UI_SERVE=preview). The Android plugins'
 * stand-ins (src/plugins/deviceUnlock.ts, privatePreview.ts, keyboardMedia.ts) are read only in a dev build,
 * so there a stand-in a page script plants must change nothing; the dev-server jobs run the app flows.
 */
const PRODUCTION_BUILD = process.env.UI_SERVE === 'preview';

test.use({ timezoneId: MIDDAY_ZONE });

test.describe('private chat on every form factor', () => {
  test.describe.configure({ timeout: 120_000 });

  test('start one: the create sheet, then the new chat already unlocked, then locked', async ({ page }, info) => {
    const server: Server = { chats: [], messages: [], blobs: {}, posted: [], created: [], nudges: 0 };
    const run = await open(page, server);

    const sheet = page.getByTestId('new-private-chat');
    await expect(sheet).toBeVisible();
    await check(page, info, run, 'private create', page.getByRole('dialog').last());

    await sheet.getByTestId('private-new-password').fill(PASSWORD);
    await sheet.getByTestId('private-confirm-password').fill(`${PASSWORD}!`);
    await expect(sheet.getByText('The two passwords do not match.')).toBeVisible();
    await expect(sheet.getByTestId('private-create')).toBeDisabled();
    await sheet.getByTestId('private-confirm-password').fill(PASSWORD);
    await sheet.getByTestId('private-understood').check();
    await sheet.getByTestId('private-create').click();
    await expect(sheet).toHaveCount(0);

    // Only public parameters went to the server: the wrapped key, its salt and stretch, the verifier and the proof. Never the password.
    const [created] = server.created;
    expect(Object.keys(created).sort()).toEqual(['auth', 'kdf', 'partner', 'verifier', 'version', 'wrapped_key']);
    expect((created.kdf as { iterations: number }).iterations).toBe(PBKDF2_ITERATIONS);
    expect(JSON.stringify(created)).not.toContain(PASSWORD);

    // The creator's key is held already: the chat opens unlocked, and a message goes out sealed.
    await expect(page.getByTestId('private-chat')).toBeVisible();
    await page.getByTestId('private-input').fill('Date night on Friday?');
    await page.getByTestId('private-send').click();
    await expect.poll(() => server.posted.length).toBe(1);
    expect(server.posted[0]).toContain('```jarvis-envelope');
    expect(server.posted[0]).not.toContain('Date night');
    expect(server.talk ?? []).toEqual([]);
    await check(page, info, run, 'private new chat', page.getByTestId('private-chat'));

    await page.getByTestId('private-lock-now').click();
    await expect(page.getByTestId('private-lock')).toBeVisible();
    done(run);
  });

  test('open one: lock screen, wrong password, unlocked with a photo and Nudge, viewer, lock on background', async ({ page }, info) => {
    const secrets = await v1Chat(PASSWORD);
    const sealedPhoto = await encryptBytes(secrets.key, new Uint8Array(PNG));
    const blobId = 'ab'.repeat(16);
    const message = async (id: number, actor: string, name: string, text: string, ago: number) => ({
      id, token: TOKEN, actor_type: 'users', actor_id: actor, actor_display_name: name, timestamp: SEC - ago, message_type: 'comment',
      message: await sealMessage(secrets.key, { t: 'text', text }),
    });
    const server: Server = {
      chats: [{ token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin', created_by: 'robin',
        created_at: SEC - 86400, kdf: { name: 'PBKDF2-SHA256', salt: secrets.salt, iterations: secrets.iterations }, verifier: secrets.verifier }],
      messages: [
        await message(1, 'robin', 'Robin', 'Thank you for this morning. A long note so the bubble wraps on a small phone and stays inside it.', 3600),
        { id: 2, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 1800, message_type: 'comment',
          message: await sealMessage(secrets.key, { t: 'image', blob: blobId, mime: 'image/png', name: 'us.png' }) },
        await message(3, 'parent', 'Parent', 'Dinner at seven, just us?', 30),
      ],
      blobs: { [blobId]: Buffer.from(sealedPhoto) },
      posted: [], created: [], nudges: 0,
    };
    const run = await open(page, server);

    // At /beloved with an existing private chat: the lock screen is shown directly.
    const lock = page.getByTestId('private-lock');
    await expect(lock).toBeVisible();
    await expect(page.getByTestId('private-feed')).toHaveCount(0);
    await check(page, info, run, 'private lock screen', page.getByTestId('private-lock'));

    await page.getByTestId('private-password').fill('not the password');
    await page.getByTestId('private-unlock').click();
    await expect(page.getByTestId('private-wrong')).toBeVisible();
    await check(page, info, run, 'private wrong password', page.getByTestId('private-lock'));

    await page.getByTestId('private-password').fill(PASSWORD);
    await page.getByTestId('private-unlock').click();
    const feed = page.getByTestId('private-feed');
    await expect(feed.getByText('Dinner at seven, just us?')).toBeVisible();
    await expect(feed.getByTestId('private-picture')).toBeVisible();
    // The picture is shown from an in-memory object URL, and cannot be dragged or saved from a menu.
    const picture = feed.getByTestId('private-picture');
    expect(await picture.getAttribute('src')).toMatch(/^blob:/);
    expect(await picture.getAttribute('draggable')).toBe('false');
    await expect(page.getByTestId('private-nudge')).toBeVisible();
    await check(page, info, run, 'private unlocked', page.getByTestId('private-chat'));

    await page.getByTestId('private-nudge').click();
    await expect.poll(() => server.nudges).toBe(1);

    await feed.getByRole('button', { name: 'View picture' }).click();
    const viewer = page.getByRole('dialog', { name: 'us.png' });
    await expect(viewer).toBeVisible();
    await check(page, info, run, 'private picture viewer', viewer);
    await viewer.getByRole('button', { name: 'Close picture' }).click();
    await expect(viewer).toHaveCount(0);

    // The app or tab going to the background locks it, and nothing decrypted stays on the page.
    await page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await expect(page.getByTestId('private-lock')).toBeVisible();
    await expect(page.getByText('Dinner at seven, just us?')).toHaveCount(0);
    expect(await page.locator('img[src^="blob:"]').count()).toBe(0);
    done(run);
  });

  test('change the password: the dialog, a wrong current password, then the history still opens with the new one', async ({ page }, info) => {
    const { server } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    const feed = page.getByTestId('private-feed');
    await expect(feed.getByText('Sent before any change')).toBeVisible();

    await page.getByTestId('private-security-open').click();
    const menu = page.getByTestId('private-security');
    await expect(menu).toBeVisible();
    // A browser has no phone lock to offer.
    await expect(menu.getByTestId('private-phone-lock-toggle')).toHaveCount(0);
    await check(page, info, run, 'private security menu', page.getByRole('dialog').last());

    await menu.getByTestId('private-change-password-open').click();
    const dialog = page.getByTestId('private-change-password');
    await expect(dialog).toBeVisible();
    const NEXT = 'a brand new shared sentence';
    await dialog.getByTestId('private-current-password').fill('not the password at all');
    await dialog.getByTestId('private-next-password').fill(NEXT);
    await dialog.getByTestId('private-next-confirm').fill(`${NEXT}?`);
    await expect(dialog.getByText('The two passwords do not match.')).toBeVisible();
    await expect(dialog.getByTestId('private-change-submit')).toBeDisabled();
    await dialog.getByTestId('private-next-confirm').fill(NEXT);
    await dialog.getByTestId('private-change-understood').check();
    await check(page, info, run, 'private change password', page.getByRole('dialog').last());

    // A wrong current password is caught on the device: nothing is sent.
    await dialog.getByTestId('private-change-submit').click();
    await expect(dialog.getByTestId('private-change-error')).toContainText('not the current password');
    expect(server.changes).toEqual([]);
    await check(page, info, run, 'private change password wrong', page.getByRole('dialog').last());

    await dialog.getByTestId('private-current-password').fill(PASSWORD);
    await dialog.getByTestId('private-change-submit').click();
    await expect(dialog).toHaveCount(0);
    expect(server.changes).toHaveLength(1);
    const [change] = server.changes!;
    expect(change.verifier).toEqual(server.chats[0].verifier);
    expect(change.auth).toBeUndefined();
    expect(JSON.stringify(change)).not.toContain(NEXT);
    expect(JSON.stringify(change)).not.toContain(PASSWORD);
    // The person who changed it stays unlocked.
    await expect(feed.getByText('Sent before any change')).toBeVisible();

    // Locked again: the old password no longer opens it, the new one opens the old messages.
    await page.getByTestId('private-lock-now').click();
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-wrong')).toBeVisible();
    await unlockWith(page, NEXT);
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();
    done(run);
  });

  test('unlock with the phone lock: turn it on with the password, then open the chat with it', async ({ page }, info) => {
    // A stand-in for the Android plugin (the dev server only): it keeps what the page gives it.
    await page.addInitScript(() => {
      const stored: Record<string, string> = {};
      (window as unknown as { __jarvisDeviceUnlockMock: unknown }).__jarvisDeviceUnlockMock = {
        available: async () => ({ available: true }),
        isEnabled: async ({ token }: { token: string }) => ({ enabled: token in stored }),
        enable: async ({ token, key }: { token: string; key: string }) => {
          stored[token] = key;
          return { enabled: true };
        },
        unlock: async ({ token }: { token: string }) => {
          if (!(token in stored)) throw new Error('Not set up');
          return { key: stored[token] };
        },
        disable: async ({ token }: { token: string }) => {
          delete stored[token];
          return { enabled: false };
        },
      };
    });
    const { server } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();

    await page.getByTestId('private-security-open').click();
    const toggle = page.getByTestId('private-phone-lock-toggle');
    if (PRODUCTION_BUILD) {
      await expect(page.getByTestId('private-security')).toBeVisible();
      await expect(toggle).toHaveCount(0);
      return done(run);
    }
    await expect(toggle).toHaveAttribute('aria-checked', 'false');
    await check(page, info, run, 'private security phone', page.getByRole('dialog').last());
    await toggle.click();
    const sheet = page.getByTestId('private-phone-lock');
    await expect(sheet).toBeVisible();
    await sheet.getByTestId('private-phone-password').fill('wrong wrong wrong');
    await sheet.getByTestId('private-phone-submit').click();
    await expect(sheet.getByTestId('private-phone-error')).toContainText('not the password');
    await check(page, info, run, 'private phone lock setup', page.getByRole('dialog').last());
    await sheet.getByTestId('private-phone-password').fill(PASSWORD);
    await sheet.getByTestId('private-phone-submit').click();
    await expect(page.getByTestId('private-phone-lock-toggle')).toHaveAttribute('aria-checked', 'true');
    await page.getByTestId('private-security').getByRole('button', { name: 'Close' }).last().click();

    // The first lock after turning it on asks the phone by itself (once per opening of the chat)...
    await page.getByTestId('private-lock-now').click();
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();
    // ...after that it waits to be asked.
    await page.getByTestId('private-lock-now').click();
    const unlock = page.getByTestId('private-phone-unlock');
    await expect(unlock).toBeVisible();
    await expect(page.getByTestId('private-use-password')).toBeVisible();
    await check(page, info, run, 'private phone unlock', page.getByTestId('private-lock'));
    await unlock.click();
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();

    // "Use password instead" always works.
    await page.getByTestId('private-lock-now').click();
    await page.getByTestId('private-use-password').click();
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed')).toBeVisible();
    done(run);
  });

  test('react, edit and see the other parent\'s reaction play once: the sheet, the burst, the chips, "Edited"', async ({ page }, info) => {
    const secrets = await v1Chat(PASSWORD);
    const blobId = 'cd'.repeat(16);
    const text = async (id: number, actor: string, name: string, body: string, ago: number) => ({
      id, token: TOKEN, actor_type: 'users', actor_id: actor, actor_display_name: name, timestamp: SEC - ago, message_type: 'comment',
      message: await sealMessage(secrets.key, { t: 'text', text: body }),
    });
    const heartId = 'f'.repeat(32);
    const server: Server = {
      chats: [{ token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin', created_by: 'robin',
        created_at: SEC - 86400, kdf: { name: 'PBKDF2-SHA256', salt: secrets.salt, iterations: secrets.iterations }, verifier: secrets.verifier }],
      messages: [
        await text(1, 'robin', 'Robin', 'Made it home. The kids are asleep and I saved you some soup.', 3600),
        { id: 2, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 1800, message_type: 'comment',
          message: await sealMessage(secrets.key, { t: 'image', blob: blobId, mime: 'image/png', name: 'sunset.png' }) },
        await text(3, 'parent', 'Parent', 'Dinner at seven, just us?', 60),
      ],
      blobs: { [blobId]: Buffer.from(await encryptBytes(secrets.key, new Uint8Array(PNG))) },
      posted: [], created: [], nudges: 0,
      // Robin loved my message while I was away: it waits, unseen, to play when I open the chat.
      marks: [{ message_id: 3, edit: null, reactions: [{ id: heartId, by: 'robin', by_name: 'Robin', own: false, at: SEC - 30, seen: false,
        sealed: await sealRecord(secrets.key, { t: 'reaction', m: 3, e: '\u2764\ufe0f' }) }] }],
    };
    const run = await open(page, server);
    // A phone with a home indicator: the sheet must sit clear of it.
    await page.evaluate(() => document.documentElement.style.setProperty('--safe-area-inset-bottom', '34px'));
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    const feed = page.getByTestId('private-feed');
    await expect(feed.getByText('Dinner at seven, just us?')).toBeVisible();

    // The waiting heart plays on open (a running animation over my bubble), then is marked seen.
    const burst = page.getByTestId('reaction-animation');
    await expect(burst).toHaveAttribute('data-kind', 'love');
    expect(await burst.evaluate((el) => el.getAnimations({ subtree: true }).length)).toBeGreaterThan(0);
    await shot(page, info, 'private reaction animation');
    await expect.poll(() => server.seen ?? []).toEqual([heartId]);
    await expect(burst).toHaveCount(0);
    const mine = feed.locator('[data-message-id="3"]').locator('..');
    await expect(mine.getByTestId('private-reaction-chip')).toHaveAttribute('aria-label', /from Robin/);
    // Seen: it does not play again on the next refresh.
    await page.waitForTimeout(5_600);
    await expect(burst).toHaveCount(0);

    // Robin's message: react only (no Edit or Delete for the other parent's words).
    await feed.getByText('Made it home.', { exact: false }).click();
    const sheet = page.getByTestId('private-message-actions');
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId('private-message-edit')).toHaveCount(0);
    await expect(sheet.getByTestId('private-message-delete')).toHaveCount(0);
    await check(page, info, run, 'private message sheet partner', sheet);
    await sheet.getByTestId('private-react-like').click();
    await expect(sheet).toHaveCount(0);
    await expect(burst).toHaveAttribute('data-kind', 'like');
    await expect.poll(() => server.reacted?.length ?? 0).toBe(1);
    // Sealed on the device: the emoji never reaches the server, and it opens to this message only.
    expect(server.reacted![0]).toContain('```jarvis-envelope');
    expect(server.reacted![0]).not.toContain('\ud83d\udc4d');
    expect(await openRecord(secrets.key, server.reacted![0])).toEqual({ t: 'reaction', m: 1, e: '\ud83d\udc4d' });
    const theirs = feed.locator('[data-message-id="1"]').locator('..');
    await expect(theirs.getByTestId('private-reaction-chip')).toHaveAttribute('aria-label', /from You/);

    // Tapping the same emoji again takes it back.
    await feed.getByText('Made it home.', { exact: false }).click();
    await expect(sheet.getByTestId('private-react-like')).toHaveAttribute('aria-pressed', 'true');
    await sheet.getByTestId('private-react-like').click();
    await expect(theirs.getByTestId('private-reaction-chip')).toHaveCount(0);

    // My message: every action, each a full-size target clear of the home indicator.
    await feed.getByText('Dinner at seven, just us?').click();
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId('private-message-edit')).toBeVisible();
    await expect(sheet.getByTestId('private-message-delete')).toBeVisible();
    await page.waitForTimeout(250); // the sheet's slide-up
    const viewport = page.viewportSize()!;
    for (const button of await sheet.locator('button:visible').all()) {
      const label = (await button.getAttribute('aria-label')) ?? (await button.innerText());
      if (label === 'Close') continue; // the backdrop behind the panel
      const box = (await button.boundingBox())!;
      expect(box.height, `${label} is a 44px target`).toBeGreaterThanOrEqual(44);
      expect(box.width, `${label} is a 44px target`).toBeGreaterThanOrEqual(44);
      expect(box.y + box.height, `${label} clears the home indicator`).toBeLessThanOrEqual(viewport.height - 34);
      expect(box.x, `${label} is on screen`).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width, `${label} is on screen`).toBeLessThanOrEqual(viewport.width);
    }
    await check(page, info, run, 'private message sheet', sheet);

    // Edit: the composer takes the text, the new version is sealed, and the bubble says it was edited.
    await sheet.getByTestId('private-message-edit').click();
    await expect(page.getByTestId('private-editing')).toBeVisible();
    await expect(page.getByTestId('private-input')).toHaveValue('Dinner at seven, just us?');
    await check(page, info, run, 'private editing', page.getByTestId('private-chat'));
    await page.getByTestId('private-input').fill('Dinner at eight, just us?');
    await page.getByTestId('private-edit-save').click();
    await expect(feed.getByText('Dinner at eight, just us?')).toBeVisible();
    await expect(page.getByTestId('private-editing')).toHaveCount(0);
    expect(server.posted).toEqual([]); // an edit is not a new message
    expect(server.edited![0]).not.toContain('Dinner at eight');
    expect(await openRecord(secrets.key, server.edited![0])).toEqual({ t: 'edit', m: 3, text: 'Dinner at eight, just us?' });
    await expect(mine.getByTestId('private-edited')).toBeVisible();
    await feed.getByText('Dinner at eight, just us?').click();
    await expect(sheet.getByTestId('private-edited-at')).toContainText('Edited at');
    await sheet.getByTestId('private-message-cancel').click();
    await check(page, info, run, 'private edited and reacted', page.getByTestId('private-chat'));

    // A reaction from Robin while the chat is open and on screen plays at once, on the next refresh.
    server.marks!.push({ message_id: 1, edit: null, reactions: [{ id: 'e'.repeat(32), by: 'robin', by_name: 'Robin', own: false, at: SEC, seen: false,
      sealed: await sealRecord(secrets.key, { t: 'reaction', m: 1, e: '\ud83d\ude4f' }) }] });
    await expect(burst).toHaveAttribute('data-kind', 'pray', { timeout: 12_000 });
    await expect.poll(() => server.seen).toEqual([heartId, 'e'.repeat(32)]);

    // A picture takes reactions in its viewer.
    await feed.getByRole('button', { name: 'View picture' }).click();
    const viewer = page.getByRole('dialog', { name: 'sunset.png' });
    await expect(viewer.getByTestId('private-reaction-row')).toBeVisible();
    await check(page, info, run, 'private picture viewer reactions', viewer);
    await viewer.getByTestId('private-react-laugh').click();
    await expect(viewer).toHaveCount(0);
    await expect(burst).toHaveAttribute('data-kind', 'laugh');
    await expect.poll(async () => openRecord(secrets.key, server.reacted!.at(-1))).toEqual({ t: 'reaction', m: 2, e: '\ud83d\ude02' });

    // With reduced motion the reaction only fades.
    await expect(burst).toHaveCount(0);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await feed.getByText('Made it home.', { exact: false }).click();
    await sheet.getByTestId('private-react-wow').click();
    await expect(burst).toHaveAttribute('data-kind', 'calm');
    await expect(burst).toHaveCount(0);

    // Delete my message for both of us: it goes to the gateway's store, and leaves the thread.
    await feed.getByText('Dinner at eight, just us?').click();
    await sheet.getByTestId('private-message-delete').click();
    await expect.poll(() => server.deleted).toEqual([3]);
    await expect(feed.getByText('Dinner at eight, just us?')).toHaveCount(0);
    // Nothing about this chat ever went through Talk.
    expect(server.talk ?? []).toEqual([]);
    done(run);
  });

  test('sent with an effect: picked by holding send, sealed so the server cannot see it, and theirs plays once', async ({ page }, info) => {
    const { server, key } = await v1Server();
    server.messages.push({ id: 2, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 60,
      message_type: 'comment', message: await sealMessage(key, { t: 'text', text: 'Happy anniversary, my love', effect: 'fireworks' }) });
    const run = await open(page, server);
    await unlockWith(page, PASSWORD);
    const feed = page.getByTestId('private-feed');
    const burst = page.getByTestId('reaction-animation');
    await expect(burst).toHaveAttribute('data-kind', 'fireworks');
    await shot(page, info, 'private effect plays');
    await expect(burst).toHaveCount(0);
    await expect(feed.locator('[data-message-id="2"]').getByTestId('message-effect')).toHaveText(/Sent with fireworks/);

    await page.getByTestId('private-input').fill('And to you. See you tonight at our place by the river');
    await page.getByTestId('private-send').hover();
    await page.mouse.down();
    await expect(page.getByTestId('effect-picker')).toBeInViewport({ ratio: 1 });
    await page.mouse.up();
    expect(server.posted).toEqual([]);
    await check(page, info, run, 'private effect picker', page.getByTestId('private-chat'));
    await page.getByTestId('send-effect-hearts').click();
    await expect.poll(() => server.posted.length).toBe(1);
    expect(server.posted[0]).not.toContain('hearts');
    expect(await openMessage(key, server.posted[0])).toEqual({ t: 'text', text: 'And to you. See you tonight at our place by the river', effect: 'hearts' });
    done(run);
  });

  test('a link in a message opens in the browser and does not open the message sheet', async ({ page, context }, info) => {
    const { server, key } = await v1Server();
    server.messages.push({ id: 2, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 60,
      message_type: 'comment', message: await sealMessage(key, { t: 'text', text: 'The cabin is https://example.com/cabin?week=2, look!' }) });
    await context.route('https://example.com/**', (route) => route.fulfill({ body: 'cabin', contentType: 'text/plain' }));
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    const link = page.getByTestId('private-link');
    await expect(link).toHaveAttribute('href', 'https://example.com/cabin?week=2');
    await expect(link).toHaveText('https://example.com/cabin?week=2');
    await check(page, info, run, 'private chat link', page.getByTestId('private-chat'), [
      // WCAG 2.5.8 exempts a link inside a sentence: its size is the text's.
      { where: /private chat link/, finding: /under 44px: https:\/\/example\.com\/cabin/, why: 'an inline link in message text' },
    ]);
    const popup = context.waitForEvent('page');
    await link.click();
    const opened = await popup;
    await opened.waitForURL('https://example.com/cabin?week=2');
    await opened.close();
    // The tap went to the link only: the message's own sheet stayed closed.
    await expect(page.getByTestId('private-message-actions')).toHaveCount(0);
    done(run);
  });

  test('link previews: made while writing, sent sealed, dropped with the X, and off in the settings', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const run = await open(page, server);
    const thumb = await thumbnail(page);
    server.previews = {
      'https://example.com/cabin': { url: 'https://example.com/cabin', title: 'The lake cabin, two bedrooms and a dock', site_name: 'Example Rentals',
        description: 'Quiet water, a fire pit and the best sunsets on the lake. Sleeps four.', kind: 'link', image: thumb },
    };
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();

    const input = page.getByTestId('private-input');
    await input.fill('This one? https://example.com/cabin');
    await expect(page.getByTestId('private-link-draft-loading')).toBeVisible();
    await check(page, info, run, 'private link preview loading', page.getByTestId('private-chat'));
    await expect(page.getByTestId('private-link-draft-card')).toContainText('The lake cabin');
    await check(page, info, run, 'private link preview draft', page.getByTestId('private-chat'));
    // Only the address went to the server, and only once.
    expect(server.previewAsks).toEqual(['https://example.com/cabin']);

    await page.getByTestId('private-send').click();
    await expect.poll(() => server.posted.length).toBe(1);
    await expect(input).toHaveValue('');
    // The preview is inside the encryption: the server sees none of it.
    expect(server.posted[0]).not.toContain('lake cabin');
    expect(server.posted[0]).not.toContain('example.com');
    const sent = await openMessage(key, server.posted[0]);
    expect(sent).toMatchObject({ t: 'text', text: 'This one? https://example.com/cabin',
      preview: { url: 'https://example.com/cabin', title: 'The lake cabin, two bedrooms and a dock', kind: 'link', image: thumb } });
    const card = page.getByTestId('private-feed').getByTestId('private-link-card');
    await expect(card).toBeVisible();
    await expect(card).toHaveAttribute('href', 'https://example.com/cabin');
    await expect(page.getByTestId('private-link-draft')).toHaveCount(0);
    await check(page, info, run, 'private link preview sent', page.getByTestId('private-chat'), [
      { where: /^private link preview sent$/, finding: /under 44px: https:\/\/example\.com\/cabin/, why: 'an inline link in message text' },
    ]);

    // The X sends the words without a preview.
    await input.fill('Or https://example.com/cabin again');
    await expect(page.getByTestId('private-link-draft-card')).toBeVisible();
    await page.getByTestId('private-link-draft-remove').click();
    await expect(page.getByTestId('private-link-draft')).toHaveCount(0);
    await page.getByTestId('private-send').click();
    await expect.poll(() => server.posted.length).toBe(2);
    await expect(input).toHaveValue('');
    expect(await openMessage(key, server.posted[1])).toEqual({ t: 'text', text: 'Or https://example.com/cabin again' });

    // A page that cannot be read: no card, and the message still goes.
    await input.fill('Broken https://example.net/gone');
    await expect.poll(() => (server.previewAsks ?? []).length).toBe(2);
    await expect(page.getByTestId('private-link-draft-loading')).toHaveCount(0);
    await expect(page.getByTestId('private-link-draft')).toHaveCount(0);
    await page.getByTestId('private-send').click();
    await expect.poll(() => server.posted.length).toBe(3);
    await expect(input).toHaveValue('');
    expect(await openMessage(key, server.posted[2])).toEqual({ t: 'text', text: 'Broken https://example.net/gone' });

    // Off in the settings: nothing about a link leaves this device.
    await page.getByTestId('private-security-open').click();
    const toggle = page.getByTestId('private-link-previews-toggle');
    await expect(toggle).toHaveAttribute('aria-checked', 'true');
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-checked', 'false');
    await check(page, info, run, 'private link previews setting', page.getByRole('dialog').last());
    await page.getByTestId('private-security').getByRole('button', { name: 'Close' }).last().click();
    await input.fill('Quiet https://example.org/private');
    await page.waitForTimeout(1500);
    await expect(page.getByTestId('private-link-draft')).toHaveCount(0);
    expect(server.previewAsks).toHaveLength(2);
    done(run);
  });

  test('received previews: a link card, and video and audio that load nothing until tapped', async ({ page, context }, info) => {
    const { server, key } = await v1Server();
    const thirdParty: string[] = [];
    page.on('request', (req) => {
      if (/youtube|ytimg|vimeo|media\.example/.test(new URL(req.url()).hostname)) thirdParty.push(req.url());
    });
    // Stand-ins for the players, so nothing leaves the test.
    await context.route(/^https:\/\/www\.youtube-nocookie\.com\//, (route) => route.fulfill({ contentType: 'text/html',
      body: '<!doctype html><body style="margin:0;background:#000;color:#fff;font:16px sans-serif;display:grid;place-items:center;height:100vh">Player</body>' }));
    await context.route(/^https:\/\/media\.example\//, (route) => route.fulfill(
      route.request().url().endsWith('.webm')
        ? { contentType: 'video/webm', body: Buffer.from(TINY_WEBM_BASE64, 'base64') }
        : { contentType: 'audio/wav', body: silentWav() }));
    const run = await open(page, server);
    const thumb = await thumbnail(page);
    const from = async (id: number, text: string, preview: Record<string, unknown>) => ({
      id, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 300 + id, message_type: 'comment',
      message: await sealMessage(key, { t: 'text', text, preview } as unknown as PrivatePayload),
    });
    server.messages.push(
      await from(2, 'For Saturday https://example.com/trail', { url: 'https://example.com/trail', title: 'Ridge trail loop', site_name: 'Trails',
        description: 'Five miles, one long climb.', kind: 'link', image: thumb }),
      await from(3, 'Our song https://youtu.be/dQw4w9WgXcQ', { url: 'https://youtu.be/dQw4w9WgXcQ', title: 'Our song (live)', site_name: 'YouTube',
        kind: 'video', image: thumb, embed: { provider: 'youtube', id: 'dQw4w9WgXcQ' } }),
      await from(4, 'Voice memo https://media.example/memo.wav', { url: 'https://media.example/memo.wav', title: 'memo.wav', site_name: 'media.example',
        kind: 'audio', embed: { provider: 'file', src: 'https://media.example/memo.wav', mime: 'audio/wav' } }),
      await from(5, 'The kids https://media.example/kids.webm', { url: 'https://media.example/kids.webm', title: 'kids.webm', site_name: 'media.example',
        kind: 'video', embed: { provider: 'file', src: 'https://media.example/kids.webm', mime: 'video/webm' } }),
    );
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    const feed = page.getByTestId('private-feed');
    await expect(feed.getByTestId('private-link-card')).toHaveCount(4);
    await expect(feed.getByText('Ridge trail loop')).toBeVisible();
    const inline = { where: /^private link cards/, finding: /under 44px: https:\/\//, why: 'an inline link in message text' };
    await check(page, info, run, 'private link cards', page.getByTestId('private-chat'), [inline]);
    // Drawn from the messages alone: no player, no picture and no file has been asked of anyone.
    expect(thirdParty).toEqual([]);
    await expect(page.locator('iframe, video[src^="http"], audio')).toHaveCount(0);

    const video = feed.locator('[data-testid="private-link-card"][data-kind="video"]').first();
    await video.getByRole('button', { name: 'Play video: Our song (live)' }).click();
    const frame = video.locator('iframe');
    await expect(frame).toBeVisible();
    expect(await frame.getAttribute('src')).toMatch(/^https:\/\/www\.youtube-nocookie\.com\/embed\/dQw4w9WgXcQ\?/);
    await expect.poll(() => thirdParty.some((u) => u.startsWith('https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ'))).toBe(true);
    // Sized to the bubble: inside it, 16:9.
    const bubble = (await video.boundingBox())!;
    const box = (await frame.boundingBox())!;
    expect(box.width).toBeLessThanOrEqual(bubble.width + 1);
    expect(Math.abs(box.width / box.height - 16 / 9)).toBeLessThan(0.05);
    // The tap played the video; it did not open the message's sheet.
    await expect(page.getByTestId('private-message-actions')).toHaveCount(0);
    await expect(page.getByTestId('private-video-player')).toHaveCount(0);
    await frame.scrollIntoViewIfNeeded();
    await check(page, info, run, 'private link video playing', page.getByTestId('private-chat'), [
      { ...inline, where: /^private link video playing$/ }]);
    expect(thirdParty.some((u) => u.includes('media.example'))).toBe(false);

    const audio = feed.locator('[data-testid="private-link-card"][data-kind="audio"]');
    await audio.getByRole('button', { name: 'Play audio: memo.wav' }).click();
    const player = audio.locator('audio');
    await expect(player).toBeVisible();
    expect(await player.getAttribute('src')).toBe('https://media.example/memo.wav');
    expect(await player.getAttribute('preload')).toBe('none');
    await audio.scrollIntoViewIfNeeded();
    await check(page, info, run, 'private link audio player', page.getByTestId('private-chat'), [
      { ...inline, where: /^private link audio player$/ }]);

    const clip = feed.locator('[data-testid="private-link-card"][data-kind="video"]').last();
    await clip.getByRole('button', { name: 'Play video: kids.webm' }).click();
    await expect(clip.locator('video')).toBeVisible();
    await expect.poll(() => thirdParty.some((u) => u === 'https://media.example/kids.webm')).toBe(true);
    await expect(page.getByTestId('private-message-actions')).toHaveCount(0);
    await expect(page.getByTestId('private-video-player')).toHaveCount(0);
    done(run);
  });

  test('received previews name the real host, and a player on a private address is only a link', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const asked: string[] = [];
    page.on('request', (req) => {
      const host = new URL(req.url()).hostname;
      if (/^(192\.168\.|10\.|127\.)|media\.example|\.local$/.test(host)) asked.push(req.url());
    });
    const run = await open(page, server);
    const from = async (id: number, text: string, preview: Record<string, unknown>) => ({
      id, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 300 + id, message_type: 'comment',
      message: await sealMessage(key, { t: 'text', text, preview } as unknown as PrivatePayload),
    });
    server.messages.push(
      // A page that calls itself something it is not: the card still names the host it lives on.
      await from(2, 'Sign in https://login-help.example.net/x', { url: 'https://login-help.example.net/x', title: 'Account check',
        site_name: 'Your Bank', kind: 'link' }),
      // A player sealed by the other device that points at this house's network: drawn as a plain link, never a player.
      await from(3, 'Cam https://news.example/cam', { url: 'https://news.example/cam', title: 'Camera clip', site_name: 'News',
        kind: 'video', embed: { provider: 'file', src: 'http://192.168.1.20/cam.mp4', mime: 'video/mp4' } }),
      await from(4, 'Memo https://news.example/memo', { url: 'https://news.example/memo', title: 'Memo', site_name: 'News',
        kind: 'audio', embed: { provider: 'file', src: 'https://media.example/memo.wav', mime: 'audio/wav' } }),
    );
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    const feed = page.getByTestId('private-feed');
    await expect(feed.getByTestId('private-link-card')).toHaveCount(3);
    const spoof = feed.getByTestId('private-link-card').filter({ hasText: 'Account check' });
    await expect(spoof.getByTestId('private-link-host')).toHaveText('login-help.example.net');
    await expect(spoof.getByTestId('private-link-host')).toBeVisible();
    await expect(spoof.getByTestId('private-link-site')).toHaveText('Your Bank');
    const cam = feed.getByTestId('private-link-card').filter({ hasText: 'Camera clip' });
    await expect(cam).toHaveAttribute('href', 'https://news.example/cam');
    await expect(feed.getByRole('button', { name: /Play video: Camera clip/ })).toHaveCount(0);
    const memo = feed.locator('[data-testid="private-link-card"][data-kind="audio"]');
    await expect(memo.getByTestId('private-link-media-host')).toHaveText('Plays from media.example');
    await expect(memo.getByTestId('private-link-media-host')).toBeVisible();
    const inline = { where: /^private link hosts/, finding: /under 44px: https:\/\//, why: 'an inline link in message text' };
    await check(page, info, run, 'private link hosts', page.getByTestId('private-chat'), [inline]);
    expect(asked).toEqual([]);
    done(run);
  });

  test('a child account: no private chat anywhere, and never a private-chat request', async ({ page }, info) => {
    const asked: string[] = [];
    page.on('request', (req) => {
      if (/\/api\/private-chat\//.test(new URL(req.url()).pathname)) asked.push(req.url());
    });
    await quietHotReload(page);
    const mocks = await mockHome(page, 'member');
    await mockHealth(page);
    await mockBible(page);
    await mockFamilyPages(page);
    const run: Run = { mocks, errors: [], found: [] };
    page.on('pageerror', (e) => run.errors.push(e.message));
    await page.goto('/family');
    await expect(page.getByText('Camping trip planning').first()).toBeVisible();
    await expect(page.locator('[data-testid^="private-lock"]')).toHaveCount(0);
    await check(page, info, run, 'child chat list', page.locator('main'));

    await page.getByTestId('chat-new').click();
    const sheet = page.getByRole('dialog').last();
    await expect(sheet).toBeVisible();
    await expect(page.getByTestId('new-private-chat-open')).toHaveCount(0);
    await expect(sheet.getByText(/private/i)).toHaveCount(0);
    await check(page, info, run, 'child new chat', sheet);
    expect(asked).toEqual([]);
    done(run);
  });

  test('lock timing: kept open for a minute after leaving, locked at once by default', async ({ page }, info) => {
    const { server } = await v1Server();
    const run = await open(page, server);
    // Inside the app, without a reload: the key lives only in memory, so a reload would always lock.
    const goInApp = (path: string) => page.evaluate((to) => {
      window.history.pushState({}, '', to);
      window.dispatchEvent(new PopStateEvent('popstate', { state: {} }));
    }, path);
    const leaveAndComeBack = async () => {
      await goInApp('/family');
      await expect(page.getByText('Camping trip planning').first()).toBeVisible();
      await expect(page.getByTestId('private-feed')).toHaveCount(0);
      await goInApp('/beloved?section=chat');
    };

    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();
    await page.getByTestId('private-security-open').click();
    const menu = page.getByTestId('private-security');
    await expect(menu.getByTestId('private-lock-after-leave')).toHaveAttribute('aria-checked', 'true');
    await menu.getByTestId('private-lock-after-1m').click();
    await expect(menu.getByTestId('private-lock-after-1m')).toHaveAttribute('aria-checked', 'true');
    await check(page, info, run, 'private lock setting', page.getByRole('dialog').last());
    await menu.getByRole('button', { name: 'Close' }).last().click();

    // Leaving and coming back within the minute: still open, no password asked.
    await leaveAndComeBack();
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();
    await expect(page.getByTestId('private-lock')).toHaveCount(0);

    // Back to the default: leaving locks at once.
    await page.getByTestId('private-security-open').click();
    await page.getByTestId('private-lock-after-leave').click();
    await page.getByTestId('private-security').getByRole('button', { name: 'Close' }).last().click();
    await leaveAndComeBack();
    await expect(page.getByTestId('private-lock')).toBeVisible();
    done(run);
  });

  test('reply reminders: one bit about a question leaves the device, and the switch in the settings is mine', async ({ page }, info) => {
    const secrets = await v1Chat(PASSWORD);
    const message = async (id: number, actor: string, name: string, text: string, ago: number) => ({
      id, token: TOKEN, actor_type: 'users', actor_id: actor, actor_display_name: name, timestamp: SEC - ago, message_type: 'comment',
      message: await sealMessage(secrets.key, { t: 'text', text }),
    });
    const server: Server = {
      chats: [{ token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin', created_by: 'robin', created_at: SEC - 86400,
        version: 1, storage: 'store', kdf: { name: 'PBKDF2-SHA256', salt: secrets.salt, iterations: secrets.iterations }, verifier: secrets.verifier }],
      messages: [
        await message(1, 'parent', 'Parent', 'Home by six', 7200),
        await message(2, 'robin', 'Robin', 'Are you free for lunch tomorrow', 600),
        await message(3, 'robin', 'Robin', 'Love you', 590),
      ],
      blobs: {}, posted: [], created: [], nudges: 0,
    };
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed').getByText('Love you')).toBeVisible();

    // Robin asked something (decided here, from the text): the server hears one bit for the newest message, once.
    await expect.poll(() => server.flags?.length ?? 0).toBe(1);
    expect(server.flags).toEqual([{ message_id: 3, expects_reply: true }]);
    expect(JSON.stringify(server.flags)).not.toMatch(/lunch|free|Love/);

    await page.getByTestId('private-security-open').click();
    const menu = page.getByTestId('private-security');
    const toggle = menu.getByTestId('private-reminders-toggle');
    await expect(toggle).toHaveAttribute('aria-checked', 'true');
    await expect(menu.getByTestId('private-reminders-summary')).toContainText('never says what was written');
    await check(page, info, run, 'private reminders on', page.getByRole('dialog').last());
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(server.reminderPuts).toEqual([false]);
    await check(page, info, run, 'private reminders off', page.getByRole('dialog').last());
    expect(server.flags).toHaveLength(1);
    done(run);
  });

  test('message text in notifications: off by default, turned on with the password (phone stand-in)', async ({ page }, info) => {
    await page.addInitScript(() => {
      const kept: Record<string, string> = {};
      (window as unknown as { __jarvisPrivatePreviewMock: unknown }).__jarvisPrivatePreviewMock = {
        available: async () => ({ available: true }),
        isEnabled: async ({ token }: { token: string }) => ({ enabled: token in kept }),
        enable: async ({ token, key }: { token: string; key: string }) => {
          kept[token] = key;
          return { enabled: true };
        },
        disable: async ({ token }: { token: string }) => {
          delete kept[token];
          return { enabled: false };
        },
      };
    });
    const { server } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed')).toBeVisible();
    await page.getByTestId('private-security-open').click();
    const toggle = page.getByTestId('private-preview-toggle');
    if (PRODUCTION_BUILD) {
      await expect(page.getByTestId('private-security')).toBeVisible();
      await expect(toggle).toHaveCount(0);
      return done(run);
    }
    await expect(toggle).toHaveAttribute('aria-checked', 'false');
    await toggle.click();
    const sheet = page.getByTestId('private-preview-setup');
    await expect(sheet.getByText('Less private')).toBeVisible();
    await sheet.getByTestId('private-preview-password').fill('wrong wrong wrong');
    await sheet.getByTestId('private-preview-submit').click();
    await expect(sheet.getByTestId('private-preview-error')).toContainText('not the password');
    await check(page, info, run, 'private preview setup', page.getByRole('dialog').last());
    await sheet.getByTestId('private-preview-password').fill(PASSWORD);
    await sheet.getByTestId('private-preview-submit').click();
    await expect(page.getByTestId('private-preview-toggle')).toHaveAttribute('aria-checked', 'true');
    await page.getByTestId('private-preview-toggle').click();
    await expect(page.getByTestId('private-preview-toggle')).toHaveAttribute('aria-checked', 'false');
    done(run);
  });

  test('a pasted or dropped photo is encrypted before it leaves the device, and a non-photo is refused', async ({ page }) => {
    const { server } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed')).toBeVisible();
    const png = [...PNG];

    await page.getByTestId('private-input').evaluate((el, bytes) => {
      const data = new DataTransfer();
      data.items.add(new File([new Uint8Array(bytes)], 'pasted.png', { type: 'image/png' }));
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
    }, png);
    await expect.poll(() => server.posted.length).toBe(1);

    await page.getByTestId('private-feed').evaluate((el, bytes) => {
      const data = new DataTransfer();
      data.items.add(new File([new Uint8Array(bytes)], 'dropped.png', { type: 'image/png' }));
      el.dispatchEvent(new DragEvent('dragover', { dataTransfer: data, bubbles: true, cancelable: true }));
      el.dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }));
    }, png);
    await expect.poll(() => server.posted.length).toBe(2);

    // Uploads are ciphertext (no PNG signature, IV + tag longer), messages are sealed envelopes naming no file.
    expect(server.uploads).toHaveLength(2);
    for (const upload of server.uploads!) {
      expect(upload.length).toBe(PNG.length + 12 + 16);
      expect(upload.includes(PNG.subarray(0, 8))).toBe(false);
    }
    for (const posted of server.posted) {
      expect(posted).toContain('```jarvis-envelope');
      expect(posted).not.toContain('pasted.png');
      expect(posted).not.toContain('dropped.png');
    }

    // A file that is not a photo is refused, and nothing is uploaded.
    await page.getByTestId('private-feed').evaluate((el) => {
      const data = new DataTransfer();
      data.items.add(new File(['secret notes'], 'notes.txt', { type: 'text/plain' }));
      el.dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }));
    });
    await expect(page.getByText('Only photos and videos can be sent in a private chat')).toBeVisible();
    expect(server.uploads).toHaveLength(2);
    expect(page.url()).toContain('/beloved?section=chat');
    done(run);
  });

  test('a GIF from the phone keyboard (GIPHY, Tenor) is encrypted, sent as a GIF and shown', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();

    // What KeyboardMediaPlugin.java hands the page when the keyboard inserts a GIF into the focused box.
    await page.getByTestId('private-input').focus();
    if (PRODUCTION_BUILD) {
      expect(await page.evaluate(() => typeof window.__jarvisKeyboardMedia)).toBe('undefined');
      expect(server.posted).toEqual([]);
      return done(run);
    }
    const taken = await page.evaluate((data) => window.__jarvisKeyboardMedia!({ mime: 'image/gif', name: 'keyboard.gif', data }), GIF.toString('base64'));
    expect(taken).toBe(true);
    await expect.poll(() => server.posted.length).toBe(1);

    // The server holds ciphertext only; inside the encryption it is a GIF, so it plays as one.
    expect(server.uploads).toHaveLength(1);
    expect(server.uploads![0].length).toBe(GIF.length + 12 + 16);
    expect(server.uploads![0].includes(GIF.subarray(0, 6))).toBe(false);
    expect(server.posted[0]).not.toContain('keyboard.gif');
    expect(await openMessage(key, server.posted[0])).toMatchObject({ t: 'image', mime: 'image/gif', name: 'keyboard.gif' });
    const picture = page.getByTestId('private-feed').getByTestId('private-picture').last();
    await expect(picture).toBeVisible();
    await expect.poll(() => picture.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
    await check(page, info, run, 'private keyboard gif sent', page.getByTestId('private-chat'));

    // Nothing focused that takes a picture: the keyboard's GIF is not lost silently.
    await page.getByTestId('private-input').blur();
    expect(await page.evaluate((data) => window.__jarvisKeyboardMedia!({ mime: 'image/gif', data }), GIF.toString('base64'))).toBe(false);
    await expect(page.getByText('GIFs and stickers can only be sent in a chat message.')).toBeVisible();
    expect(server.uploads).toHaveLength(1);
    done(run);
  });

  test('an animated GIF pauses on its frame, stays paused through a lock, a reload and the viewer, and plays in a new session', async ({ page }, info) => {
    const { server, key } = await v1Server();
    // Two frames a fifth of a second each: red, then blue.
    const moving = Buffer.from(fakeGif(160, 100, [[220, 38, 38], [37, 99, 235]], 20));
    const blobId = 'cd'.repeat(16);
    server.blobs[blobId] = Buffer.from(await encryptBytes(key, new Uint8Array(moving)));
    server.messages.push({ id: 2, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 120,
      message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: blobId, mime: 'image/gif', name: 'dance.gif' }) });
    const blobReads: string[] = [];
    page.on('request', (req) => {
      if (req.url().includes(`/blobs/${blobId}`)) blobReads.push(req.url());
    });
    const run = await open(page, server);
    const unlockChat = async () => {
      await unlockWith(page, PASSWORD);
      await expect(page.getByTestId('private-feed').getByText('Sent before any change')).toBeVisible();
    };
    await unlockChat();
    const feed = page.getByTestId('private-feed');
    const toggle = feed.getByRole('button', { name: 'Pause animation' });
    await expect(toggle).toBeVisible();
    await expect(toggle).toHaveAttribute('aria-pressed', 'false');
    const box = (await toggle.boundingBox())!;
    expect(box.width).toBeGreaterThanOrEqual(44);
    expect(box.height).toBeGreaterThanOrEqual(44);
    await expect(feed.getByTestId('private-picture')).toBeVisible();
    await check(page, info, run, 'private gif playing', page.getByTestId('private-chat'));

    // Paused: the frame on screen is drawn on a canvas and stays put; nothing is asked of the server.
    const reads = blobReads.length;
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');
    const still = feed.getByTestId('animation-still');
    await expect(still).toBeVisible();
    await expect(feed.getByTestId('private-picture')).toBeHidden();
    const pixel = () => still.evaluate((c: HTMLCanvasElement) => Array.from(c.getContext('2d')!.getImageData(80, 50, 1, 1).data.slice(0, 3)));
    const frozen = await pixel();
    expect([[220, 38, 38], [37, 99, 235]].some((rgb) => rgb.every((v, i) => Math.abs(v - frozen[i]) < 12))).toBe(true);
    await page.waitForTimeout(700);
    expect(await pixel()).toEqual(frozen);
    expect(blobReads.length).toBe(reads);
    await check(page, info, run, 'private gif paused', page.getByTestId('private-chat'));

    // The keyboard works it too.
    await toggle.focus();
    await page.keyboard.press('Enter');
    await expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await page.keyboard.press('Space');
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');

    // Tapping the picture still opens the viewer, which shows it paused too, with its own control.
    await feed.getByRole('button', { name: 'View picture' }).click();
    const viewer = page.getByRole('dialog', { name: 'dance.gif' });
    await expect(viewer).toBeVisible();
    await expect(viewer.getByRole('button', { name: 'Pause animation' })).toHaveAttribute('aria-pressed', 'true');
    await expect(viewer.getByTestId('animation-still')).toBeVisible();
    await check(page, info, run, 'private gif viewer paused', viewer);
    await viewer.getByRole('button', { name: 'Close picture' }).click();
    await expect(viewer).toHaveCount(0);

    // Locked and opened again: decrypted again into a new object URL, still paused (the choice is the picture's, not the URL's).
    const firstUrl = await feed.getByTestId('private-picture').getAttribute('src');
    await page.getByTestId('private-lock-now').click();
    await expect(page.getByTestId('private-lock')).toBeVisible();
    await unlockWith(page, PASSWORD);
    await expect(feed.getByTestId('animation-still')).toBeVisible();
    await expect(feed.getByRole('button', { name: 'Pause animation' })).toHaveAttribute('aria-pressed', 'true');
    expect(await feed.getByTestId('private-picture').getAttribute('src')).not.toBe(firstUrl);
    // Nothing about the picture is stored: one id and one word.
    const stored = await page.evaluate(() => window.sessionStorage.getItem('jarvis_animated_paused_v1'));
    expect(JSON.parse(stored!)).toEqual({ [`private:${TOKEN}:${blobId}`]: 'paused' });

    // A reload in the same session: still paused.
    await page.reload();
    // At /beloved, the lock screen is shown directly.
    await expect(page.getByTestId('private-lock')).toBeVisible();
    await unlockChat();
    await expect(feed.getByRole('button', { name: 'Pause animation' })).toHaveAttribute('aria-pressed', 'true');
    await expect(feed.getByTestId('animation-still')).toBeVisible();

    // A new session plays again.
    await page.evaluate(() => window.sessionStorage.clear());
    await page.reload();
    // At /beloved, the lock screen is shown directly.
    await expect(page.getByTestId('private-lock')).toBeVisible();
    await unlockChat();
    await expect(feed.getByRole('button', { name: 'Pause animation' })).toHaveAttribute('aria-pressed', 'false');
    await expect(feed.getByTestId('animation-still')).toHaveCount(0);

    // Asking for reduced motion starts it paused, until play is pressed this session.
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.evaluate(() => window.sessionStorage.clear());
    await page.reload();
    // At /beloved, the lock screen is shown directly.
    await expect(page.getByTestId('private-lock')).toBeVisible();
    await unlockChat();
    const reduced = feed.getByRole('button', { name: 'Pause animation' });
    await expect(reduced).toHaveAttribute('aria-pressed', 'true');
    await reduced.click();
    await expect(reduced).toHaveAttribute('aria-pressed', 'false');
    await expect(feed.getByTestId('private-picture')).toBeVisible();
    done(run);
  });

  test('the in-app camera: front and back, take, send encrypted, nothing left behind', async ({ page }, info) => {
    // A stand-in camera: a canvas stream, recording what was asked for and whether it was stopped.
    await page.addInitScript(() => {
      const log = { facing: [] as string[], stopped: 0 };
      (window as unknown as { __cameraLog: typeof log }).__cameraLog = log;
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: {
          getUserMedia: async (constraints: MediaStreamConstraints) => {
            const video = constraints.video as { facingMode?: { ideal?: string } };
            log.facing.push(String(video?.facingMode?.ideal));
            const canvas = document.createElement('canvas');
            canvas.width = 640;
            canvas.height = 480;
            const ctx = canvas.getContext('2d')!;
            const draw = () => {
              ctx.fillStyle = log.facing.length % 2 ? '#c2410c' : '#0369a1';
              ctx.fillRect(0, 0, 640, 480);
              ctx.fillStyle = '#fff';
              ctx.fillRect(200, 140, 240, 200);
            };
            draw();
            const timer = setInterval(draw, 100);
            const stream = canvas.captureStream(10);
            for (const track of stream.getTracks()) {
              const stop = track.stop.bind(track);
              track.stop = () => {
                log.stopped += 1;
                clearInterval(timer);
                stop();
              };
            }
            return stream;
          },
        },
      });
    });
    const { server } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed')).toBeVisible();
    // Never the system camera: no capture input anywhere on the page.
    expect(await page.locator('input[capture]').count()).toBe(0);

    await page.getByTestId('private-camera-open').click();
    const camera = page.getByTestId('private-camera');
    await expect(camera.getByTestId('private-camera-shutter')).toBeEnabled();
    await check(page, info, run, 'private camera', camera);
    await camera.getByTestId('private-camera-flip').click();
    await expect(camera.getByTestId('private-camera-shutter')).toBeEnabled();
    // The back camera first, then the front (the dev build's strict mode may ask twice for each).
    const asked = await page.evaluate(() => (window as unknown as { __cameraLog: { facing: string[] } }).__cameraLog.facing);
    expect(asked.filter((f, i) => f !== asked[i - 1])).toEqual(['environment', 'user']);

    await camera.getByTestId('private-camera-shutter').click();
    await expect(camera.getByTestId('private-camera-still')).toBeVisible();
    await check(page, info, run, 'private camera taken', camera);
    await camera.getByTestId('private-camera-send').click();
    await expect(camera).toHaveCount(0);
    await expect.poll(() => server.posted.length).toBe(1);
    expect(server.posted[0]).toContain('```jarvis-envelope');
    const [upload] = server.uploads!;
    // Ciphertext: not a JPEG (FF D8) on the wire.
    expect(upload[0] === 0xff && upload[1] === 0xd8).toBe(false);
    expect(await page.evaluate(() => (window as unknown as { __cameraLog: { stopped: number } }).__cameraLog.stopped)).toBeGreaterThanOrEqual(2);
    done(run);
  });

  test('the encrypted gallery: every photo by day with its time, opened full screen, commented on by both', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const photoA = 'cd'.repeat(16);
    const photoB = 'ef'.repeat(16);
    server.blobs[photoA] = Buffer.from(await encryptBytes(key, new Uint8Array(PNG)));
    server.blobs[photoB] = Buffer.from(await encryptBytes(key, new Uint8Array(PNG)));
    server.messages.push(
      // An older photo with no time inside: the gallery uses when Talk got it.
      { id: 2, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 3 * 86400,
        message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: photoA, mime: 'image/png' }) },
      { id: 3, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent', timestamp: SEC - 120,
        message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: photoB, mime: 'image/png', sent_at: SEC - 120, taken_at: SEC - 600 }) },
      { id: 4, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 60,
        message_type: 'comment', message: await sealMessage(key, { t: 'comment', blob: photoB, text: 'What a view' }) },
    );
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    // In the thread a comment shows as a reply to a photo.
    const bubble = page.getByTestId('private-comment-bubble');
    await expect(bubble).toContainText('On a photo');
    await expect(bubble).toContainText('What a view');

    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(2);
    await expect(gallery.getByTestId('private-gallery-count')).toHaveText('2 photos');
    await expect(gallery.getByRole('heading', { name: 'Today' })).toBeVisible();
    await expect(gallery.locator('img[src^="blob:"]')).toHaveCount(2);
    await check(page, info, run, 'private gallery', gallery);

    await gallery.getByTestId('private-gallery-tile').first().click();
    const viewer = page.getByTestId('private-gallery-viewer');
    await expect(viewer.getByTestId('private-gallery-stamp')).toContainText('Sent');
    await expect(viewer.getByTestId('private-gallery-comment')).toContainText('What a view');
    expect(await viewer.locator('img').first().getAttribute('draggable')).toBe('false');
    await viewer.getByTestId('private-gallery-comment-input').fill('Best weekend');
    await viewer.getByTestId('private-gallery-comment-send').click();
    await expect.poll(() => server.posted.length).toBe(1);
    // The comment is a sealed message: neither its text nor which photo it is about is readable on the server.
    expect(server.posted[0]).toContain('```jarvis-envelope');
    expect(server.posted[0]).not.toContain('Best weekend');
    expect(server.posted[0]).not.toContain(photoB);
    await expect(viewer.getByTestId('private-gallery-comment')).toHaveCount(2);
    await check(page, info, run, 'private gallery viewer', viewer);
    await viewer.getByRole('button', { name: 'Back to the gallery' }).click();
    await gallery.getByRole('button', { name: 'Close gallery' }).click();
    await expect(gallery).toHaveCount(0);

    // Tapping a comment in the thread opens its photo.
    await page.getByTestId('private-comment-bubble').first().click();
    await expect(page.getByTestId('private-gallery-viewer')).toBeVisible();
    await page.getByRole('button', { name: 'Back to the gallery' }).click();
    await page.getByRole('button', { name: 'Close gallery' }).click();

    // Locking wipes it: no decrypted picture is left on the page.
    await page.getByTestId('private-lock-now').click();
    expect(await page.locator('img[src^="blob:"]').count()).toBe(0);
    done(run);
  });

  test('the gallery is opt-in: old stills stay, GIFs leave, and pictures go in and out by button, by picking several or by a "save to gallery" reply', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const still = 'a1'.repeat(16);
    const gifB = 'b2'.repeat(16);
    const gifC = 'c3'.repeat(16);
    server.blobs[still] = Buffer.from(await encryptBytes(key, new Uint8Array(PNG)));
    server.blobs[gifB] = Buffer.from(await encryptBytes(key, new Uint8Array(GIF)));
    server.blobs[gifC] = Buffer.from(await encryptBytes(key, new Uint8Array(GIF)));
    server.messages.push(
      { id: 2, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 3 * 86400,
        message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: still, mime: 'image/png' }) },
      { id: 3, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent', timestamp: SEC - 2 * 86400,
        message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: gifB, mime: 'image/gif' }) },
      { id: 4, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 86400,
        message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: gifC, mime: 'image/gif' }) },
    );
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-media-bubble')).toHaveCount(3);

    // The first gallery opening writes the start: the old still stays, the old GIFs (read on this phone) leave.
    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    await expect.poll(async () => (await galleryRecords(key, server)).starts.length).toBe(1);
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(1);
    await expect(gallery.getByTestId('private-gallery-tile').first()).toHaveAttribute('data-blob', still);
    await gallery.getByRole('button', { name: 'Close gallery' }).click();

    // One GIF in from its viewer.
    await page.getByRole('button', { name: 'View picture' }).nth(1).click();
    const actions = page.getByTestId('private-media-actions');
    await expect(actions.getByTestId('private-media-gallery')).toHaveText('Add to gallery');
    await check(page, info, run, 'private picture viewer gallery actions', page.getByRole('dialog').last());
    await actions.getByTestId('private-media-gallery').click();
    await expect.poll(async () => (await galleryRecords(key, server)).marks.length).toBe(1);
    await expect(actions.getByTestId('private-media-gallery')).toHaveText('Remove from gallery');
    await page.getByRole('button', { name: 'Close picture' }).click();

    // Several at once: Pick several, then tap the other GIF in the thread.
    await page.getByRole('button', { name: 'View picture' }).nth(2).click();
    await page.getByTestId('private-media-pick').click();
    const bar = page.getByTestId('private-picking-bar');
    await expect(bar.getByTestId('private-picking-count')).toHaveText('1 picked');
    await page.getByTestId('private-media-bubble').first().click();
    await expect(bar.getByTestId('private-picking-count')).toHaveText('2 picked');
    await expect(page.getByTestId('private-media-bubble').first()).toHaveAttribute('data-picked', 'true');
    await check(page, info, run, 'private thread picking for the gallery', page.getByTestId('private-chat'));
    await bar.getByTestId('private-picking-add').click();
    await expect(bar).toHaveCount(0);
    await expect.poll(async () => (await galleryRecords(key, server)).marks.length).toBe(2);

    // The server learns nothing: every record is sealed, names no picture and is the same size.
    const records = await galleryRecords(key, server);
    const sizes = new Set([...records.marks, ...records.starts].map((e) => e.sealed.length));
    expect(sizes.size).toBe(1);
    for (const e of server.entries ?? []) for (const blob of [still, gifB, gifC]) expect(e.sealed).not.toContain(blob);
    expect(records.marks[1].payload).toMatchObject({ t: 'gallery', op: 'add' });

    await page.getByTestId('private-gallery-open').click();
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(3);

    // Out of the gallery (not the chat), two at once.
    await gallery.getByTestId('private-gallery-select').click();
    await gallery.locator(`[data-testid="private-gallery-tile"][data-blob="${gifB}"]`).click();
    await gallery.locator(`[data-testid="private-gallery-tile"][data-blob="${gifC}"]`).click();
    await check(page, info, run, 'private gallery remove selection', gallery);
    await gallery.getByTestId('private-gallery-selection-remove').click();
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(1);
    // And one from its viewer: the gallery is empty, the chat still has all three.
    await gallery.getByTestId('private-gallery-tile').first().click();
    await page.getByTestId('private-gallery-remove').click();
    await expect(gallery.getByTestId('private-gallery-empty')).toBeVisible();
    await gallery.getByRole('button', { name: 'Close gallery' }).click();
    await expect(page.getByTestId('private-media-bubble')).toHaveCount(3);
    expect(server.deleted ?? []).toEqual([]);

    // A "save to gallery" reply to the still puts it back, on both phones (the reply is the sealed record).
    await page.getByRole('button', { name: 'View picture' }).first().click();
    await page.getByTestId('private-media-reply').click();
    await expect(page.getByTestId('private-replying')).toContainText('Answering a photo');
    await check(page, info, run, 'private thread answering a photo', page.getByTestId('private-chat'));
    await page.getByTestId('private-input').fill('Save this to the gallery!');
    await page.getByTestId('private-send').click();
    await expect.poll(() => server.posted.length).toBe(1);
    expect(server.posted[0]).not.toContain(still);
    expect(server.posted[0]).not.toContain('gallery');
    const reply = await openMessage(key, server.posted[0]);
    expect(reply).toMatchObject({ t: 'text', text: 'Save this to the gallery!', quote: { m: 2, blob: still } });
    await expect(page.getByTestId('private-gallery-command-note')).toHaveText('Saved the photo to the gallery');
    await expect(page.getByTestId('private-quote')).toHaveText('Answering a photo');
    // The same words with nothing answered are only words.
    await page.getByTestId('private-input').fill('we should save to gallery later?');
    await page.getByTestId('private-send').click();
    await expect.poll(() => server.posted.length).toBe(2);
    await expect(page.getByTestId('private-gallery-command-note')).toHaveCount(1);

    await page.getByTestId('private-gallery-open').click();
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(1);
    await expect(gallery.getByTestId('private-gallery-tile').first()).toHaveAttribute('data-blob', still);
    await check(page, info, run, 'private gallery after a save reply', gallery);
    await gallery.getByRole('button', { name: 'Close gallery' }).click();
    await page.getByTestId('private-lock-now').click();
    expect(await page.locator('img[src^="blob:"]').count()).toBe(0);
    done(run);
  });

  test('the gallery grid, filters, selecting, the viewer swiped and zoomed, and the slideshow with its settings', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const run = await open(page, server);
    // Made-up pictures of different shapes, drawn by the page's own canvas (no real photo anywhere).
    const shapes: Array<[number, number]> = [[640, 400], [300, 480], [800, 300], [500, 500]];
    const drawn = await page.evaluate((sizes) => sizes.map(([w, h], i) => {
      const canvas = document.createElement('canvas');
      canvas.width = w;
      canvas.height = h;
      const g = canvas.getContext('2d')!;
      const grad = g.createLinearGradient(0, 0, w, h);
      grad.addColorStop(0, `hsl(${i * 80} 70% 55%)`);
      grad.addColorStop(1, `hsl(${i * 80 + 40} 60% 30%)`);
      g.fillStyle = grad;
      g.fillRect(0, 0, w, h);
      return canvas.toDataURL('image/jpeg', 0.8);
    }), shapes);
    const jpeg = (dataUrl: string) => new Uint8Array(Buffer.from(dataUrl.split(',')[1], 'base64'));
    for (const [i, url] of drawn.entries()) {
      const blob = String(i + 1).padStart(32, 'a');
      server.blobs[blob] = Buffer.from(await encryptBytes(key, jpeg(url)));
      server.messages.push({ id: 2 + i, token: TOKEN, actor_type: 'users', actor_id: i % 2 ? 'robin' : 'parent',
        actor_display_name: i % 2 ? 'Robin' : 'Parent', timestamp: SEC - 900 + i * 60, message_type: 'comment',
        message: await sealMessage(key, { t: 'image', blob, mime: 'image/jpeg', sent_at: SEC - 900 + i * 60 }) });
    }
    // And one clip, sealed in pieces like the app sends it.
    const poster = 'b'.repeat(32);
    server.blobs[poster] = Buffer.from(await encryptBytes(key, jpeg(drawn[2])));
    let piece = 0;
    const sealed = await encryptVideo(key, new Blob([Buffer.from(TINY_WEBM_BASE64, 'base64')]), async (bytes) => {
      const id = String(piece++).padStart(32, 'c');
      server.blobs[id] = Buffer.from(bytes);
      return id;
    });
    server.messages.push({ id: 10, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 60,
      message_type: 'comment', message: await sealMessage(key, { t: 'video', mime: 'video/webm', size: sealed.size, duration: 2,
        poster, chunks: sealed.chunks, clip: sealed.clip, chunk_bytes: sealed.chunk_bytes, sent_at: SEC - 60 }) });

    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    const tiles = gallery.getByTestId('private-gallery-tile');
    await expect(tiles).toHaveCount(5);
    await expect(gallery.getByTestId('private-gallery-count')).toHaveText('4 photos, 1 video');
    await expect(gallery.locator('img[src^="blob:"]')).toHaveCount(5);

    // Justified rows: once decrypted, each picture keeps its shape, the tiles of a row share one height.
    await expect.poll(async () => {
      const boxes = await tiles.evaluateAll((els) => els.map((el) => el.getBoundingClientRect()).map((r) => [Math.round(r.width), Math.round(r.height)]));
      return new Set(boxes.map(([w]) => w)).size > 1;
    }).toBe(true);
    await check(page, info, run, 'private gallery grid', gallery);

    // Filters.
    await gallery.getByTestId('private-gallery-filter-videos').click();
    await expect(tiles).toHaveCount(1);
    await gallery.getByTestId('private-gallery-filter-photos').click();
    await expect(tiles).toHaveCount(4);
    await gallery.getByTestId('private-gallery-filter-all').click();
    await expect(tiles).toHaveCount(5);

    // Selecting two, then a slideshow of just those.
    await gallery.getByTestId('private-gallery-select').click();
    await tiles.nth(1).click();
    await tiles.nth(2).click();
    await expect(gallery.getByTestId('private-gallery-selected-count')).toHaveText('2 selected');
    await expect(tiles.nth(1)).toHaveAttribute('aria-pressed', 'true');
    await check(page, info, run, 'private gallery selecting', gallery);
    await gallery.getByTestId('private-gallery-selection-slideshow').click();
    const startSheet = page.getByTestId('gallery-start-sheet');
    await expect(startSheet.getByTestId('gallery-start-count')).toHaveText('2 pictures, about 10 seconds');
    await startSheet.getByTestId('gallery-start-play').click();
    const show = page.getByTestId('private-slideshow');
    await expect(show.getByTestId('private-slideshow-position')).toHaveText('1 of 2');
    await page.keyboard.press('Escape');
    await expect(show).toHaveCount(0);
    await gallery.getByRole('button', { name: 'Stop selecting' }).click();
    await expect(gallery.getByTestId('private-gallery-selected-count')).toHaveCount(0);

    // The viewer: arrow keys and a swipe move through the gallery, a double tap zooms.
    await tiles.nth(1).click();
    const viewer = page.getByTestId('private-gallery-viewer');
    await expect(viewer.getByTestId('private-gallery-position')).toHaveText('2 of 5');
    await page.keyboard.press('ArrowRight');
    await expect(viewer.getByTestId('private-gallery-position')).toHaveText('3 of 5');
    await page.keyboard.press('ArrowLeft');
    await expect(viewer.getByTestId('private-gallery-position')).toHaveText('2 of 5');
    const stage = viewer.getByTestId('private-gallery-stage');
    await expect(viewer.getByTestId('private-gallery-photo')).toBeVisible();
    const box = (await stage.boundingBox())!;
    const cy = box.y + box.height / 2;
    await page.mouse.move(box.x + box.width * 0.8, cy);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.5, cy, { steps: 6 });
    await page.mouse.move(box.x + box.width * 0.2, cy, { steps: 6 });
    await page.mouse.up();
    await expect(viewer.getByTestId('private-gallery-position')).toHaveText('3 of 5');
    await expect(viewer.getByTestId('private-gallery-photo')).toBeVisible();
    await page.mouse.click(box.x + box.width / 2, cy);
    await page.mouse.click(box.x + box.width / 2, cy);
    const fit = viewer.getByTestId('private-gallery-zoom-reset');
    await expect(fit).toContainText('250%');
    await check(page, info, run, 'private gallery viewer zoomed', viewer);
    await fit.click();
    await expect(fit).toHaveCount(0);

    // A slideshow from this picture: the start sheet offers From this picture,
    // the show plays, its settings change, it pauses and skips, and Esc leaves it.
    await viewer.getByTestId('private-gallery-viewer-slideshow').click();
    await expect(viewer).toHaveCount(0);
    await startSheet.getByTestId('gallery-start-order-from-current').click();
    await startSheet.getByTestId('gallery-start-play').click();
    await expect(show).toHaveAttribute('data-playing', 'true');
    await expect(show.getByTestId('private-slideshow-position')).toHaveText('1 of 5');
    await expect(show.getByTestId('private-slideshow-current')).toHaveAttribute('data-blob', String(3).padStart(32, 'a'));
    await page.keyboard.press(' ');
    await expect(show).toHaveAttribute('data-playing', 'false');
    await show.getByTestId('private-slideshow-settings-open').click();
    const settings = show.getByTestId('private-slideshow-settings');
    await settings.getByTestId('private-slideshow-settings-interval').fill('3');
    await settings.getByRole('button', { name: 'Fade' }).click();
    await settings.getByRole('button', { name: 'Repeat' }).click();
    await expect(settings.getByTestId('private-slideshow-settings-interval-label')).toHaveText('3 seconds');
    await expect(settings.getByRole('button', { name: 'Fade' })).toHaveAttribute('aria-pressed', 'true');
    await expect(settings.getByRole('button', { name: 'Repeat' })).toHaveAttribute('aria-pressed', 'false');
    await check(page, info, run, 'private slideshow settings', show);
    await settings.getByRole('button', { name: 'Shuffled' }).click();
    await expect(show.getByTestId('private-slideshow-position')).toHaveText('1 of 5 | shuffled');
    await settings.getByRole('button', { name: 'From this picture' }).click();
    await expect(show.getByTestId('private-slideshow-current')).toHaveAttribute('data-blob', String(3).padStart(32, 'a'));
    await show.getByTestId('private-slideshow-settings-open').click();
    await expect(settings).toHaveCount(0);
    await page.keyboard.press('ArrowRight');
    await expect(show.getByTestId('private-slideshow-position')).toHaveText('2 of 5');
    await check(page, info, run, 'private slideshow paused', show);
    // Playing again moves on by itself after 3 seconds.
    await page.keyboard.press(' ');
    await expect(show).toHaveAttribute('data-playing', 'true');
    await expect(show.getByTestId('private-slideshow-position')).toHaveText('3 of 5', { timeout: 10_000 });
    await page.keyboard.press('Escape');
    if (await show.count()) await page.keyboard.press('Escape');
    await expect(show).toHaveCount(0);
    await expect(gallery).toBeVisible();
    await gallery.getByRole('button', { name: 'Close gallery' }).click();

    // Locking wipes it all.
    await page.getByTestId('private-lock-now').click();
    expect(await page.locator('img[src^="blob:"]').count()).toBe(0);
    done(run);
  });

  test('the slideshow says when a clip cannot be decrypted and moves on, and closing lands on the last picture', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const run = await open(page, server);
    const photo = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = 640;
      canvas.height = 400;
      const g = canvas.getContext('2d')!;
      g.fillStyle = 'hsl(200 60% 45%)';
      g.fillRect(0, 0, 640, 400);
      return canvas.toDataURL('image/jpeg', 0.8);
    });
    const jpeg = new Uint8Array(Buffer.from(photo.split(',')[1], 'base64'));
    const photoBlob = 'a'.repeat(32);
    server.blobs[photoBlob] = Buffer.from(await encryptBytes(key, jpeg));
    server.messages.push({ id: 2, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent', timestamp: SEC - 900,
      message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: photoBlob, mime: 'image/jpeg', sent_at: SEC - 900 }) });
    // A clip whose first piece was damaged on the way: its poster opens, the clip itself never will.
    const poster = 'b'.repeat(32);
    server.blobs[poster] = Buffer.from(await encryptBytes(key, jpeg));
    let piece = 0;
    const sealed = await encryptVideo(key, new Blob([Buffer.from(TINY_WEBM_BASE64, 'base64')]), async (bytes) => {
      const id = String(piece++).padStart(32, 'c');
      server.blobs[id] = Buffer.from(bytes);
      return id;
    });
    server.blobs[sealed.chunks[0]] = Buffer.alloc(server.blobs[sealed.chunks[0]].length, 7);
    server.messages.push({ id: 3, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 60,
      message_type: 'comment', message: await sealMessage(key, { t: 'video', mime: 'video/webm', size: sealed.size, duration: 2,
        poster, chunks: sealed.chunks, clip: sealed.clip, chunk_bytes: sealed.chunk_bytes, sent_at: SEC - 60 }) });

    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    const tiles = gallery.getByTestId('private-gallery-tile');
    await expect(tiles).toHaveCount(2);

    // A slideshow from the clip: it cannot be decrypted, the slide says so, and the show goes on by itself.
    await gallery.getByRole('button', { name: /^Video from/ }).click();
    const viewer = page.getByTestId('private-gallery-viewer');
    await viewer.getByTestId('private-gallery-viewer-slideshow').click();
    const startSheet = page.getByTestId('gallery-start-sheet');
    await startSheet.getByTestId('gallery-start-play').click();
    const show = page.getByTestId('private-slideshow');
    await expect(show.getByTestId('private-slideshow-position')).toHaveText('1 of 2');
    const note = show.getByTestId('private-slideshow-video-failed');
    await expect(note).toContainText('This video could not be decrypted');
    await expect(note).toContainText('Skipping to the next one.');
    await check(page, info, run, 'private slideshow clip failed', show);
    await expect(show.getByTestId('private-slideshow-position')).toHaveText('2 of 2', { timeout: 10_000 });
    await expect(show.getByTestId('private-slideshow-current')).toHaveAttribute('data-blob', photoBlob);
    await expect(note).toHaveCount(0);

    // Closing goes back to the grid on the picture last shown.
    await page.keyboard.press(' ');
    await show.getByRole('button', { name: 'Close slideshow' }).click();
    await expect(show).toHaveCount(0);
    const landed = gallery.locator(`[data-testid="private-gallery-tile"][data-blob="${photoBlob}"]`);
    await expect(landed).toBeFocused();
    await expect(landed).toBeInViewport();
    done(run);
  });

  test('add pictures to the gallery without sending them, and import a Between export: by the day taken, never in the chat', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByText('Sent before any change')).toBeVisible();
    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    await expect(gallery.getByTestId('private-gallery-empty')).toHaveText('Nothing in the gallery yet.');
    await expect(gallery.getByText(/Add pictures from the chat with Add to gallery/)).toBeVisible();
    // The first phone to open the gallery writes its opt-in start: one sealed entry, before anything is added.
    await expect.poll(async () => (await galleryRecords(key, server)).starts.length).toBe(1);
    await check(page, info, run, 'private gallery empty', gallery);
    await gallery.getByTestId('private-gallery-add').click();
    const sheet = page.getByTestId('private-gallery-import');
    await expect(sheet.getByRole('heading', { name: 'Import from Between' })).toBeVisible();
    await check(page, info, run, 'private gallery add pictures', sheet);

    // Two pictures from the phone (made-up EXIF: an old date, a made-up camera and place) and the same one again.
    const first = Buffer.from(fakeJpeg({ dateTimeOriginal: '2016:05:12 14:30:00', make: 'Acme', model: 'Pocket 7', gps: { lat: 10.5, lon: 20.25 } }, 1));
    const second = Buffer.from(fakeJpeg(undefined, 2));
    const chooser = page.waitForEvent('filechooser');
    await sheet.getByTestId('private-import-phone').click();
    await (await chooser).setFiles([
      { name: 'IMG_0001.jpg', mimeType: 'image/jpeg', buffer: first },
      { name: 'IMG_20180704_211509.jpg', mimeType: 'image/jpeg', buffer: second },
      { name: 'IMG_0001 copy.jpg', mimeType: 'image/jpeg', buffer: first },
    ]);
    const result = sheet.getByTestId('private-import-result');
    await expect(result).toContainText('2 added, 1 already in the gallery');
    await expect(sheet.getByTestId('private-import-originals')).toContainText('still on your phone');
    await check(page, info, run, 'private gallery add pictures done', sheet);

    // Encrypted before it left: the blobs are not the pictures, and the entries say nothing readable.
    expect(server.uploads?.length).toBe(2);
    expect(server.uploads?.some((u) => u.includes(first.subarray(0, 64)))).toBe(false);
    const { added } = await galleryRecords(key, server);
    expect(added.length).toBe(2);
    for (const e of added) {
      expect(e.sealed).toContain('```jarvis-envelope');
      for (const secret of ['IMG_', 'Acme', '10.5', '2016']) expect(e.sealed).not.toContain(secret);
    }
    const opened = await openMessage(key, added[0].sealed);
    // The first of the two identical files (in name order) is the one kept.
    expect(opened).toMatchObject({ t: 'added', name: 'IMG_0001 copy.jpg', camera: 'Acme Pocket 7', taken_from: 'exif', source: 'phone' });
    // Never a chat message: nothing was posted to Talk.
    expect(server.posted).toEqual([]);

    // A Between backup zip: the picture already in is skipped, the new one lands on its folder's date, the video is left out.
    const zip = new JSZip();
    zip.file('Between/photos/IMG_0001.jpg', first);
    zip.file('Between/photos/2012-12-25/photo_3.jpg', Buffer.from(fakeJpeg(undefined, 3)));
    zip.file('Between/videos/clip.mp4', Buffer.from([0, 0, 0, 24]));
    const between = page.waitForEvent('filechooser');
    await sheet.getByTestId('private-import-between').click();
    await (await between).setFiles({ name: 'between-backup.zip', mimeType: 'application/zip', buffer: Buffer.from(await zip.generateAsync({ type: 'uint8array' })) });
    await expect(result).toContainText('1 added, 1 already in the gallery');
    await expect(result).toContainText('1 video was left out');
    await sheet.getByRole('button', { name: 'Close' }).click();
    await expect(sheet).toHaveCount(0);

    // In the gallery by the day each was taken, years apart, for both parents.
    await expect(gallery.getByTestId('private-gallery-count')).toHaveText('3 photos');
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(3);
    await expect(gallery.getByRole('heading', { name: /2016/ })).toBeVisible();
    await expect(gallery.getByRole('heading', { name: /2012/ })).toBeVisible();
    // Tiles only: on December 25 the 2012 picture is also shown under "On this day".
    await expect(gallery.getByTestId('private-gallery-tile').locator('img[src^="blob:"]')).toHaveCount(3);
    await check(page, info, run, 'private gallery with imported pictures', gallery);

    await gallery.getByRole('button', { name: /taken .*2016/ }).click();
    const viewer = page.getByTestId('private-gallery-viewer');
    await expect(viewer.getByTestId('private-gallery-stamp')).toContainText('Taken');
    await expect(viewer.getByTestId('private-gallery-details')).toContainText('IMG_0001 copy.jpg');
    await expect(viewer.getByTestId('private-gallery-details')).toContainText('Acme Pocket 7');
    await expect(viewer.getByTestId('private-gallery-place')).toContainText('10.5000, 20.2500');
    // Comments work as on a sent picture: a sealed chat message naming the picture.
    await viewer.getByTestId('private-gallery-comment-input').fill('Our first trip');
    await viewer.getByTestId('private-gallery-comment-send').click();
    await expect.poll(() => server.posted.length).toBe(1);
    expect(server.posted[0]).not.toContain('Our first trip');
    await expect(viewer.getByTestId('private-gallery-comment')).toContainText('Our first trip');
    await check(page, info, run, 'private gallery imported picture', viewer);

    // Removing it removes the entry and its encrypted picture.
    await viewer.getByTestId('private-gallery-delete').click();
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(2);
    expect((await galleryRecords(key, server)).added.length).toBe(2);
    await gallery.getByRole('button', { name: 'Close gallery' }).click();

    // The thread shows the comment, never the added pictures themselves.
    await expect(page.getByTestId('private-picture')).toHaveCount(0);
    await page.getByTestId('private-lock-now').click();
    expect(await page.locator('img[src^="blob:"]').count()).toBe(0);
    done(run);
  });

  test('a video clip from the phone: sent encrypted in pieces with its poster, shown with its length, played, in the gallery, deleted', async ({ page }, info) => {
    const { server, key } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    const feed = page.getByTestId('private-feed');
    await expect(feed.getByText('Sent before any change')).toBeVisible();

    // Picked through the same chooser as photos (on Android, the WebView's file chooser), which offers videos too.
    const accept = await page.getByTestId('private-file-input').getAttribute('accept');
    expect(accept).toContain('video/mp4');
    expect(accept).toContain('video/*');
    expect(await page.locator('input[capture]').count()).toBe(0);
    const clip = Buffer.from(TINY_WEBM_BASE64, 'base64');
    const chooser = page.waitForEvent('filechooser');
    await page.getByTestId('private-pick').click();
    await (await chooser).setFiles({ name: 'kids-in-the-garden.webm', mimeType: 'video/webm', buffer: clip });
    await expect.poll(() => server.posted.length).toBe(1);

    // The server got opaque blobs (the poster and one piece) and a sealed message naming none of it readably.
    expect(server.uploads).toHaveLength(2);
    for (const upload of server.uploads!) {
      expect(upload.includes(clip.subarray(0, 4)), 'no WebM signature on the wire').toBe(false);
      expect(upload[0] === 0xff && upload[1] === 0xd8, 'no JPEG signature on the wire').toBe(false);
    }
    const posted = server.posted[0];
    expect(posted).toContain('```jarvis-envelope');
    for (const secret of ['kids-in-the-garden', 'video', 'webm']) expect(posted).not.toContain(secret);
    const opened = await openMessage(key, posted);
    expect(opened).toMatchObject({ t: 'video', mime: 'video/webm', size: clip.length, width: 64, height: 36, name: 'kids-in-the-garden.webm', chunk_bytes: 4 * 1024 * 1024 });
    if (opened?.t !== 'video') throw new Error('not a video');
    expect(opened.duration).toBeGreaterThan(1.5);
    expect(opened.duration).toBeLessThan(2.5);
    expect(opened.chunks).toHaveLength(1);
    expect(opened.sent_at).toBeGreaterThan(0);
    // The message names its blobs for the server, so deleting it deletes them too.
    expect(server.messageBlobs![0].sort()).toEqual([...opened.chunks, opened.poster].sort());
    // A piece is the clip plus IV and tag; the poster is a picture of its own.
    expect(server.blobs[opened.chunks[0]].length).toBe(clip.length + 28);

    // The bubble: the decrypted poster, a play button and the length.
    const bubble = feed.getByTestId('private-video');
    await expect(bubble).toBeVisible();
    await expect(bubble).toHaveAttribute('aria-label', 'Play video, 0:02');
    await expect(bubble.getByTestId('private-video-duration')).toHaveText('0:02');
    expect(await bubble.getByTestId('private-video-poster').getAttribute('src')).toMatch(/^blob:/);
    expect(await bubble.getByTestId('private-video-poster').getAttribute('draggable')).toBe('false');
    await check(page, info, run, 'private video bubble', page.getByTestId('private-chat'));

    // The player: decrypted into memory, played from a blob: URL, with reactions and delete.
    await bubble.click();
    const player = page.getByTestId('private-video-player');
    const playing = player.getByTestId('private-video-playing');
    await expect(playing).toBeVisible();
    const src = (await playing.getAttribute('src'))!;
    expect(src).toMatch(/^blob:/);
    expect(await playing.getAttribute('controlslist')).toContain('nodownload');
    await expect.poll(() => playing.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThanOrEqual(1);
    expect(await playing.evaluate((v: HTMLVideoElement) => [v.videoWidth, v.videoHeight])).toEqual([64, 36]);
    await expect(player.getByTestId('private-reaction-row')).toBeVisible();
    await check(page, info, run, 'private video player', player);
    await player.getByRole('button', { name: 'Close video' }).click();
    await expect(player).toHaveCount(0);
    // Closing let go of the decrypted clip at once.
    expect(await page.evaluate(async (url) => fetch(url).then(() => 'alive', () => 'revoked'), src)).toBe('revoked');

    // A reaction from the player, sealed like any other.
    await bubble.click();
    await player.getByTestId('private-react-love').click();
    await expect(player).toHaveCount(0);
    await expect.poll(async () => openRecord(key, server.reacted?.at(-1))).toEqual({ t: 'reaction', m: 2, e: '❤️' });

    // The gallery shows the clip beside the photos, with its length, and plays it.
    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    await expect(gallery.getByTestId('private-gallery-count')).toHaveText('1 video');
    const tile = gallery.getByTestId('private-gallery-tile');
    await expect(tile).toHaveAttribute('aria-label', /^Video from Parent, .*0:02/);
    await expect(tile.getByTestId('private-gallery-video-duration')).toHaveText('0:02');
    await check(page, info, run, 'private gallery with a video', gallery);
    await tile.click();
    const viewer = page.getByTestId('private-gallery-viewer');
    await viewer.getByTestId('private-gallery-video-play').click();
    await expect(viewer.getByTestId('private-gallery-video-playing')).toHaveAttribute('src', /^blob:/);
    await expect(viewer.getByTestId('private-gallery-comment-input')).toHaveAttribute('placeholder', 'Comment on this video');
    await check(page, info, run, 'private gallery video viewer', viewer);
    await viewer.getByRole('button', { name: 'Back to the gallery' }).click();
    await gallery.getByRole('button', { name: 'Close gallery' }).click();

    // Delete for both: the message, then (belt and braces with the server) every piece and the poster.
    await bubble.click();
    await player.getByTestId('private-video-delete').click();
    await expect.poll(() => server.deleted).toEqual([2]);
    await expect.poll(() => (server.blobsDeleted ?? []).slice().sort()).toEqual([...opened.chunks, opened.poster].sort());
    await expect(feed.getByTestId('private-video')).toHaveCount(0);

    // Locking leaves nothing decrypted on the page.
    await page.getByTestId('private-lock-now').click();
    expect(await page.locator('[src^="blob:"]').count()).toBe(0);
    expect(server.talk ?? []).toEqual([]);
    done(run);
  });

  test('a video recorded in the app: the timer, stop, watch it back, send it encrypted; nothing left running', async ({ page }, info) => {
    // A stand-in camera and microphone: a drawn stream and a tone, so Chromium's own MediaRecorder records a real clip.
    await page.addInitScript(() => {
      const log = { stopped: 0, audio: [] as boolean[] };
      (window as unknown as { __recLog: typeof log }).__recLog = log;
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: {
          getUserMedia: async (constraints: MediaStreamConstraints) => {
            log.audio.push(Boolean(constraints.audio));
            const canvas = document.createElement('canvas');
            canvas.width = 320;
            canvas.height = 180;
            const ctx = canvas.getContext('2d')!;
            let frame = 0;
            const draw = () => {
              frame += 1;
              ctx.fillStyle = '#7c3aed';
              ctx.fillRect(0, 0, 320, 180);
              ctx.fillStyle = '#fde68a';
              ctx.fillRect((frame * 8) % 320, 60, 60, 60);
            };
            draw();
            const timer = setInterval(draw, 50);
            const stream = canvas.captureStream(20);
            if (constraints.audio) {
              const audio = new AudioContext();
              const tone = audio.createOscillator();
              const out = audio.createMediaStreamDestination();
              tone.connect(out);
              tone.start();
              for (const track of out.stream.getAudioTracks()) stream.addTrack(track);
            }
            for (const track of stream.getTracks()) {
              const stop = track.stop.bind(track);
              track.stop = () => {
                log.stopped += 1;
                clearInterval(timer);
                stop();
              };
            }
            return stream;
          },
        },
      });
    });
    const { server, key } = await v1Server();
    const run = await open(page, server);
    // At /beloved, the lock screen is shown directly.
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-feed')).toBeVisible();

    // One camera button: photo first, then switch to video.
    await page.getByTestId('private-camera-open').click();
    await page.getByTestId('private-camera').getByTestId('private-mode-video').click();
    const recorder = page.getByTestId('private-recorder');
    await expect(recorder.getByTestId('private-recorder-record')).toBeEnabled();
    await expect(recorder.getByTestId('private-recorder-timer')).toHaveText('0:00 / 3:00');
    await check(page, info, run, 'private recorder', recorder);

    await recorder.getByTestId('private-recorder-record').click();
    const stop = recorder.getByTestId('private-recorder-stop');
    await expect(stop).toBeVisible();
    // The flip is off while recording; the clock runs.
    await expect(recorder.getByTestId('private-recorder-flip')).toBeDisabled();
    await expect(recorder.getByTestId('private-recorder-timer')).toHaveText('0:02 / 3:00', { timeout: 6_000 });
    await check(page, info, run, 'private recorder recording', recorder);
    await stop.click();

    // Watch it back from memory, then send.
    const review = recorder.getByTestId('private-recorder-review');
    await expect(review).toBeVisible();
    expect(await review.getAttribute('src')).toMatch(/^blob:/);
    await expect(recorder.getByTestId('private-recorder-length')).toContainText('0:0');
    await check(page, info, run, 'private recorder review', recorder);
    await recorder.getByTestId('private-recorder-send').click();
    await expect(recorder).toHaveCount(0);
    await expect.poll(() => server.posted.length).toBe(1);

    const opened = await openMessage(key, server.posted[0]);
    expect(opened).toMatchObject({ t: 'video', width: 320, height: 180 });
    if (opened?.t !== 'video') throw new Error('not a video');
    // MP4 where the browser records and plays it, WebM otherwise.
    expect(['video/mp4', 'video/webm']).toContain(opened.mime);
    expect(opened.duration).toBeGreaterThanOrEqual(2);
    expect(opened.duration).toBeLessThan(10);
    expect(opened.taken_at).toBeGreaterThan(0);
    expect(server.uploads).toHaveLength(1 + opened.chunks.length);
    const log = await page.evaluate(() => (window as unknown as { __recLog: { stopped: number; audio: boolean[] } }).__recLog);
    // The photo camera asks for no sound; the recorder asks for the microphone.
    expect(log.audio[0]).toBe(false);
    expect(log.audio).toContain(true);
    // Camera and microphone both stopped.
    expect(log.stopped).toBeGreaterThanOrEqual(2);

    // It plays back for the other parent too: the bubble, then the player.
    const bubble = page.getByTestId('private-feed').getByTestId('private-video');
    await expect(bubble).toBeVisible();
    await bubble.click();
    await expect(page.getByTestId('private-video-playing')).toHaveAttribute('src', /^blob:/);
    await page.getByRole('button', { name: 'Close video' }).click();
    done(run);
  });
});
