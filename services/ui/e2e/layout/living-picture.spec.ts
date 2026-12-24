import { test, expect as baseExpect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { mockBelovedShell } from '../fixtures/belovedMocks';
import { screenFindings, settle, shot, quietHotReload, type Allowed } from '../fixtures/pageAudit';
import { deriveKey, encryptBytes, decryptBytes, makeVerifier, openMessage, sealMessage, toBase64, randomBytes, PBKDF2_ITERATIONS } from '../../src/lib/privateChatCrypto';

const expect = baseExpect.configure({ timeout: 20_000 });

const PASSWORD = 'a long shared sentence';
const TOKEN = 'roomprivate1';
const SEC = Math.floor(Date.now() / 1000);

/**
 * A real PNG drawn by the page's own canvas: two clearly different pictures
 * (a warm scene and a cool one) so the living-picture preview genuinely moves
 * between frames. Drawn here rather than hard-coded so the bytes are always a
 * valid image the browser can decode.
 */
async function drawnPng(page: Page, which: 'warm' | 'cool'): Promise<Buffer> {
  const dataUrl = await page.evaluate((kind) => {
    const canvas = document.createElement('canvas');
    canvas.width = 120;
    canvas.height = 90;
    const g = canvas.getContext('2d')!;
    if (kind === 'warm') {
      const sky = g.createLinearGradient(0, 0, 0, 90);
      sky.addColorStop(0, '#f59e0b');
      sky.addColorStop(1, '#7c2d12');
      g.fillStyle = sky;
      g.fillRect(0, 0, 120, 90);
      g.fillStyle = '#fca5a5';
      g.beginPath();
      g.arc(90, 25, 14, 0, Math.PI * 2);
      g.fill();
    } else {
      const sky = g.createLinearGradient(0, 0, 0, 90);
      sky.addColorStop(0, '#1e3a8a');
      sky.addColorStop(1, '#0f172a');
      g.fillStyle = sky;
      g.fillRect(0, 0, 120, 90);
      g.fillStyle = '#bfdbfe';
      g.beginPath();
      g.arc(30, 25, 12, 0, Math.PI * 2);
      g.fill();
    }
    return canvas.toDataURL('image/png');
  }, which);
  return Buffer.from(dataUrl.split(',')[1], 'base64');
}

interface Run { mocks: unknown; errors: string[]; found: string[] }

interface Server {
  chats: Array<Record<string, unknown>>;
  created: Array<Record<string, unknown>>;
  messages: Array<Record<string, unknown>>;
  blobs: Record<string, Buffer>;
  uploads: Buffer[];
  posted: string[];
  entries: Array<Record<string, unknown>>;
  marks: Array<Record<string, unknown>>;
}

async function v1Chat(password: string) {
  const kdf = { salt: toBase64(randomBytes(16)), iterations: PBKDF2_ITERATIONS };
  const key = await deriveKey(password, kdf);
  return { key, ...kdf, verifier: await makeVerifier(key) };
}

async function unlockWith(page: Page, password: string) {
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
  await page.goto('/beloved?section=chat');
  await expect(page.getByTestId(server.chats.length ? 'private-lock' : 'new-private-chat')).toBeVisible();
  return { mocks, errors, found: [] };
}

async function serve(page: Page, server: Server) {
  await page.route(/\/api\/(private-chat\/|communication\/talk\/(conversations|messages|read)(\?|$|\/))/, async (route) => {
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
      const chat = { token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin',
        created_by: 'parent', created_at: SEC, version: 2, kdf: body.kdf, wrapped_key: body.wrapped_key, verifier: body.verifier };
      server.chats.push(chat);
      return route.fulfill({ json: chat });
    }
    if (p === `/api/private-chat/chats/${TOKEN}` && req.method() === 'GET') {
      return route.fulfill({ json: server.chats[0] });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/password` && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>;
      server.chats[0] = { ...server.chats[0], version: 2, kdf: body.kdf, wrapped_key: body.wrapped_key };
      return route.fulfill({ json: { ...server.chats[0], notified: ['robin'] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/blobs` && req.method() === 'POST') {
      const body = req.postDataBuffer() ?? Buffer.alloc(0);
      server.uploads.push(body);
      const id = (server.uploads.length).toString(16).padStart(32, '0');
      server.blobs[id] = body;
      return route.fulfill({ json: { id, size: body.length } });
    }
    const blob = /^\/api\/private-chat\/chats\/[^/]+\/blobs\/([0-9a-f]+)$/.exec(p);
    if (blob && req.method() === 'DELETE') {
      delete server.blobs[blob[1]];
      return route.fulfill({ json: { deleted: blob[1] } });
    }
    if (blob) {
      return route.fulfill({ body: server.blobs[blob[1]], contentType: 'application/octet-stream', headers: { 'cache-control': 'no-store' } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/gallery` && req.method() === 'GET') {
      return route.fulfill({ json: { entries: server.entries ?? [] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/gallery` && req.method() === 'POST') {
      const entries = (server.entries ??= []);
      const id = (entries.length + 1).toString(16).padStart(32, 'e');
      entries.push({ id, at: Math.floor(Date.now() / 1000), own: true, by_name: 'Parent', sealed: String((req.postDataJSON() as { sealed?: string }).sealed) });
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
    if (p === `/api/private-chat/chats/${TOKEN}/messages` && req.method() === 'GET') {
      return route.fulfill({ json: { status: 'SUCCESS', source: 'store', detail: { messages: server.messages } } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/messages` && req.method() === 'POST') {
      const body = req.postDataJSON() as { sealed?: string; blobs?: string[] };
      server.posted.push(body.sealed ?? '');
      const nextId = Math.max(0, ...server.messages.map((m) => Number(m.id) || 0)) + 1;
      server.messages.push({ id: nextId, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent',
        timestamp: Math.floor(Date.now() / 1000), message_type: 'comment', message: body.sealed, deleted: false });
      return route.fulfill({ json: { status: 'SUCCESS', message: 'Sent.', detail: { message: { id: nextId } } } });
    }
    return route.fallback();
  });
}

async function check(page: Page, info: TestInfo, run: Run, where: string, scope: Locator, allowed: Allowed[] = []): Promise<void> {
  await settle(page);
  run.found.push(...await screenFindings(page, scope, where, allowed));
  await shot(page, info, where.replace(/\W+/g, '-'));
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
}

test.describe('living pictures: merge photos into a moving picture', () => {
  // WebKit's Playwright route interception reports a File body as 0 bytes
  // (route().postDataBuffer()), so the encrypted-upload assertion cannot be
  // evaluated there; a probe against a real HTTP server received the full
  // body on WebKit, proving the app's upload path itself is correct.
  // iPhone is a bonus size: the five required sizes run this spec unskipped.
  test.skip(
    ({ browserName }) => browserName === 'webkit',
    'route interception cannot see File bodies on WebKit; the five required sizes still run this'
  );

  test.describe.configure({ timeout: 120_000 });

  test('open, preview really moves, make, saved encrypted, gone on lock, cancel leaves nothing', async ({ page }, info) => {
    const secrets = await v1Chat(PASSWORD);
    const key = secrets.key;
    const blobA = 'cd'.repeat(16);
    const blobB = 'ef'.repeat(16);
    // Draw the two pictures in the page (a real canvas) so the bytes are valid.
    await page.goto('about:blank');
    const warmPng = await drawnPng(page, 'warm');
    const coolPng = await drawnPng(page, 'cool');
    const server: Server = {
      chats: [{ token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin',
        created_by: 'robin', created_at: SEC - 86400, version: 1,
        kdf: { name: 'PBKDF2-SHA256', salt: secrets.salt, iterations: secrets.iterations }, verifier: secrets.verifier }],
      messages: [
        { id: 1, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 3600,
          message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: blobA, mime: 'image/png' }) },
        { id: 2, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent', timestamp: SEC - 120,
          message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: blobB, mime: 'image/png' }) },
      ],
      blobs: {
        [blobA]: Buffer.from(await encryptBytes(key, warmPng)),
        [blobB]: Buffer.from(await encryptBytes(key, coolPng)),
      },
      created: [], uploads: [], posted: [], entries: [], marks: [],
    };

    const run = await open(page, server);
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-chat')).toBeVisible();

    // Open the gallery: two photos are there.
    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    await expect(gallery).toBeVisible();
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(2);
    await check(page, info, run, 'living picture gallery', gallery);

    // Select both photos and bring to life: enter selection mode, tap both tiles.
    await page.getByTestId('private-gallery-select').click();
    await gallery.getByTestId('private-gallery-tile').first().click();
    await gallery.getByTestId('private-gallery-tile').last().click();
    await expect(page.getByTestId('private-gallery-selection-bring-to-life')).toBeVisible();
    await page.getByTestId('private-gallery-selection-bring-to-life').click();

    // Open: the editor appears over the gallery.
    const editor = page.getByTestId('living-picture-editor');
    await expect(editor).toBeVisible();
    await check(page, info, run, 'living picture editor', editor);

    // Preview really moves: two frames taken apart in time differ. Under normal
    // motion the preview auto-plays; make sure it is playing before comparing.
    const play = page.getByTestId('living-picture-editor-play-preview');
    await expect(play).toBeVisible();
    if ((await play.getAttribute('aria-pressed')) === 'false') await play.click();
    await expect(page.getByTestId('living-picture-editor-make')).toBeEnabled();
    const canvas = page.getByTestId('living-picture-preview');
    await page.waitForTimeout(400);
    const frame1 = await canvas.screenshot();
    await page.waitForTimeout(500);
    const frame2 = await canvas.screenshot();
    expect(frame1.toString('hex')).not.toBe(frame2.toString('hex'));

    // Cancel leaves nothing: closing without making saves nothing.
    await page.getByTestId('living-picture-editor-close').click();
    await expect(editor).toHaveCount(0);
    expect(server.uploads.length).toBe(0);
    expect(server.posted.length).toBe(0);

    // Make it: the film is rendered, encrypted and stored like a phone video.
    await page.getByTestId('private-gallery-selection-bring-to-life').click();
    await expect(editor).toBeVisible();
    const beforeUploads = server.uploads.length;
    const beforePosted = server.posted.length;
    await page.getByTestId('living-picture-editor-length').fill('3');
    await page.getByTestId('living-picture-editor-text').fill('The evening we walked along the whole lake and back again');
    await page.getByTestId('living-picture-editor-loop-round').click();
    await page.getByTestId('living-picture-editor-shape-square').click();
    await expect(page.getByTestId('living-picture-editor-make')).toBeEnabled();
    await check(page, info, run, 'living picture chosen', editor);
    await page.getByTestId('living-picture-editor-make').click();
    await expect(page.getByTestId('living-picture-editor-stop')).toBeVisible();
    await expect.poll(() => server.uploads.length, { timeout: 60_000 }).toBeGreaterThan(beforeUploads);
    await expect.poll(() => server.posted.length, { timeout: 10_000 }).toBeGreaterThan(beforePosted);
    // What was stored is a film of the chosen length and shape, readable only with the key.
    const sent = await openMessage(key, server.posted[server.posted.length - 1]);
    expect(sent).toMatchObject({ t: 'video', duration: 3 });
    const { width, height, poster } = sent as { width: number; height: number; poster: string };
    expect(width).toBe(height);
    const still = Buffer.from(await decryptBytes(key, new Uint8Array(server.blobs[poster])));
    expect(still.subarray(0, 2).toString('hex')).toBe('ffd8');
    expect(server.blobs[poster].subarray(0, 2).toString('hex')).not.toBe('ffd8');
    await expect(editor).toHaveCount(0);

    // Gone on lock: locking the chat clears the private screen and the editor.
    await gallery.getByRole('button', { name: 'Close gallery' }).click();
    await expect(gallery).toHaveCount(0);
    await page.getByTestId('private-lock-now').click();
    await expect(page.getByTestId('private-lock')).toBeVisible();
    done(run);
  });
});
