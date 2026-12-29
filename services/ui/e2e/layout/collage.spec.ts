import { test, expect as baseExpect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { mockBelovedShell } from '../fixtures/belovedMocks';
import { screenFindings, settle, shot, quietHotReload, type Allowed } from '../fixtures/pageAudit';
import { enlargeText } from '../fixtures/cutText';
import { deriveKey, encryptBytes, makeVerifier, openMessage, sealMessage, toBase64, randomBytes, PBKDF2_ITERATIONS } from '../../src/lib/privateChatCrypto';

const expect = baseExpect.configure({ timeout: 20_000 });

const PASSWORD = 'a long shared sentence';
const TOKEN = 'roomprivate1';
const SEC = Math.floor(Date.now() / 1000);

async function drawnPng(page: Page, which: 'warm' | 'cool' | 'green'): Promise<Buffer> {
  const dataUrl = await page.evaluate((kind) => {
    const canvas = document.createElement('canvas');
    canvas.width = 120;
    canvas.height = 90;
    const g = canvas.getContext('2d')!;
    const colours: Record<string, [string, string, string]> = {
      warm: ['#f59e0b', '#7c2d12', '#fca5a5'],
      cool: ['#1e3a8a', '#0f172a', '#bfdbfe'],
      green: ['#166534', '#052e16', '#bbf7d0'],
    };
    const [top, bottom, dot] = colours[kind];
    const sky = g.createLinearGradient(0, 0, 0, 90);
    sky.addColorStop(0, top);
    sky.addColorStop(1, bottom);
    g.fillStyle = sky;
    g.fillRect(0, 0, 120, 90);
    g.fillStyle = dot;
    g.beginPath();
    g.arc(kind === 'cool' ? 30 : 90, 25, 14, 0, Math.PI * 2);
    g.fill();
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

async function serve(page: Page, server: Server) {
  await page.route(/\/api\/(private-chat\/|communication\/talk\/(conversations|messages|read)(\?|$|\/))/, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    if (p === '/api/private-chat/status') {
      return route.fulfill({ json: { eligible: true, reason: null, chats: server.chats, min_iterations: PBKDF2_ITERATIONS,
        partners: [{ username: 'robin', display_name: 'Robin' }] } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}` && req.method() === 'GET') {
      return route.fulfill({ json: server.chats[0] });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/blobs` && req.method() === 'POST') {
      const body = req.postDataBuffer() ?? Buffer.alloc(0);
      server.uploads.push(body);
      const id = (server.uploads.length).toString(16).padStart(32, '0');
      server.blobs[id] = body;
      return route.fulfill({ json: { id, size: body.length } });
    }
    const blob = /^\/api\/private-chat\/chats\/[^/]+\/blobs\/([0-9a-f]+)$/.exec(p);
    if (blob && req.method() === 'DELETE') { delete server.blobs[blob[1]]; return route.fulfill({ json: { deleted: blob[1] } }); }
    if (blob) return route.fulfill({ body: server.blobs[blob[1]], contentType: 'application/octet-stream', headers: { 'cache-control': 'no-store' } });
    if (p === `/api/private-chat/chats/${TOKEN}/gallery` && req.method() === 'GET') return route.fulfill({ json: { entries: server.entries ?? [] } });
    if (p === `/api/private-chat/chats/${TOKEN}/gallery` && req.method() === 'POST') {
      const entries = (server.entries ??= []);
      const id = (entries.length + 1).toString(16).padStart(32, 'e');
      entries.push({ id, at: Math.floor(Date.now() / 1000), own: true, by_name: 'Parent', sealed: String((req.postDataJSON() as { sealed?: string }).sealed) });
      return route.fulfill({ json: { id, at: Math.floor(Date.now() / 1000) } });
    }
    if (p === `/api/private-chat/chats/${TOKEN}/marks` && req.method() === 'GET') return route.fulfill({ json: { marks: server.marks ?? [] } });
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
  await expect(page.getByTestId('private-lock')).toBeVisible();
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
}

test.describe('gallery collage: make one picture from several', () => {
  test.describe.configure({ timeout: 120_000 });
  test.skip(({ browserName }) => browserName === 'webkit', 'route interception cannot see File bodies on WebKit; desktop and small-phone Chromium projects cover this');

  test('choose layout, swap, move and zoom, add text and stickers, save a new encrypted picture', async ({ page }, info) => {
    const secrets = await v1Chat(PASSWORD);
    const key = secrets.key;
    await page.goto('about:blank');
    const warmPng = await drawnPng(page, 'warm');
    const coolPng = await drawnPng(page, 'cool');
    const greenPng = await drawnPng(page, 'green');
    const blobA = 'aa'.repeat(16);
    const blobB = 'bb'.repeat(16);
    const blobC = 'cc'.repeat(16);
    const server: Server = {
      chats: [{ token: TOKEN, beloved: true, members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin',
        created_by: 'robin', created_at: SEC - 86400, version: 1,
        kdf: { name: 'PBKDF2-SHA256', salt: secrets.salt, iterations: secrets.iterations }, verifier: secrets.verifier }],
      messages: [
        { id: 1, token: TOKEN, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', timestamp: SEC - 3600,
          message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: blobA, mime: 'image/png', name: 'Warm.png' }) },
        { id: 2, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent', timestamp: SEC - 120,
          message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: blobB, mime: 'image/png', name: 'Cool.png' }) },
        { id: 3, token: TOKEN, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent', timestamp: SEC - 60,
          message_type: 'comment', message: await sealMessage(key, { t: 'image', blob: blobC, mime: 'image/png', name: 'Green.png' }) },
      ],
      blobs: {
        [blobA]: Buffer.from(await encryptBytes(key, warmPng)),
        [blobB]: Buffer.from(await encryptBytes(key, coolPng)),
        [blobC]: Buffer.from(await encryptBytes(key, greenPng)),
      },
      created: [], uploads: [], posted: [], entries: [], marks: [],
    };

    const run = await open(page, server);
    await unlockWith(page, PASSWORD);
    await expect(page.getByTestId('private-chat')).toBeVisible();

    await page.getByTestId('private-gallery-open').click();
    const gallery = page.getByTestId('private-gallery');
    await expect(gallery).toBeVisible();
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(3);
    await check(page, info, run, 'collage gallery', gallery);

    // Select three pictures, then open the collage editor.
    await page.getByTestId('private-gallery-select').click();
    const tiles = gallery.getByTestId('private-gallery-tile');
    await tiles.nth(0).click();
    await tiles.nth(1).click();
    await tiles.nth(2).click();
    const openCollage = page.getByTestId('private-gallery-selection-collage');
    await expect(openCollage).toBeVisible();
    await openCollage.click();

    const editor = page.getByTestId('collage-editor');
    await expect(editor).toBeVisible();
    await expect(page.getByTestId('collage-preview')).toBeVisible();
    await check(page, info, run, 'collage editor', editor);

    // The editor stays usable with the phone's 130% text enlargement: nothing
    // clips, overlaps or escapes, and every control keeps its touch target.
    await enlargeText(page, 1.3);
    await settle(page);
    run.found.push(...(await screenFindings(page, editor, 'collage editor enlarged text')));
    await shot(page, info, 'collage-editor-enlarged-text');
    await page.evaluate(() => {
      for (const el of document.querySelectorAll<HTMLElement>('[data-zoomed]')) {
        el.style.removeProperty('font-size');
        el.style.removeProperty('line-height');
        delete el.dataset.zoomed;
      }
    });
    await settle(page);

    // Choose a different layout. The preview stays visible and changes.
    const layoutButtons = editor.locator('[data-testid^="collage-layout-"]');
    await expect(layoutButtons.first()).toBeVisible();
    const beforeLayout = await page.getByTestId('collage-preview').screenshot();
    const countLayouts = await layoutButtons.count();
    if (countLayouts > 1) {
      await layoutButtons.nth(1).click();
      await expect(layoutButtons.nth(1)).toHaveAttribute('aria-pressed', 'true');
    }

    // Swap two pictures by dragging one tile onto another in the order strip.
    const first = page.getByTestId('collage-picture-0');
    const third = page.getByTestId('collage-picture-2');
    await expect(first).toBeVisible();
    await expect(third).toBeVisible();
    await third.dragTo(first);
    await expect(page.getByTestId('collage-picture-0')).toBeVisible();

    // Move and zoom inside the selected cell.
    const preview = page.getByTestId('collage-preview');
    const box = await preview.boundingBox();
    if (box) {
      await page.mouse.move(box.x + box.width * 0.25, box.y + box.height * 0.5);
      await page.mouse.down();
      await page.mouse.move(box.x + box.width * 0.35, box.y + box.height * 0.45);
      await page.mouse.up();
    }
    const zoom = page.getByTestId('collage-zoom');
    await zoom.evaluate((el) => {
      const input = el as HTMLInputElement;
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
      setter?.call(input, '2');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await expect(zoom).toHaveValue('2');

    // Add text: type it, add it, then edit its colour and size.
    await page.getByTestId('collage-text-input').waitFor({ state: 'visible' });
    await page.getByTestId('collage-text-input').fill('Our day');
    await page.getByTestId('collage-add-text').click();
    await expect(page.getByTestId('collage-overlay-chip-0')).toHaveText('Our day');
    await expect(page.getByTestId('collage-overlay-editor')).toBeVisible();
    await page.getByTestId('collage-overlay-colour-0').click();
    await expect(page.getByTestId('collage-overlay-colour-0')).toHaveAttribute('aria-pressed', 'true');
    await page.getByTestId('collage-overlay-size').evaluate((el) => {
      const input = el as HTMLInputElement;
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
      setter?.call(input, '1.5');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await expect(page.getByTestId('collage-overlay-size')).toHaveValue('1.5');
    // Restack the overlay: bring forward then send back.
    await page.getByTestId('collage-overlay-forward').click();
    await page.getByTestId('collage-overlay-back').click();

    // Add a sticker and drag it on the picture.
    await page.getByTestId('collage-sticker-0').click();
    await expect(page.getByTestId('collage-overlay-chip-1')).toBeVisible();
    const overlayBox = await preview.boundingBox();
    if (overlayBox) {
      // The new sticker sits in the middle of the picture.
      await page.mouse.move(overlayBox.x + overlayBox.width * 0.5, overlayBox.y + overlayBox.height * 0.5);
      await page.mouse.down();
      await page.mouse.move(overlayBox.x + overlayBox.width * 0.4, overlayBox.y + overlayBox.height * 0.42);
      await page.mouse.up();
    }
    await expect(page.getByTestId('collage-overlay-chip-1')).toHaveText('⭐');
    await check(page, info, run, 'collage editor with text and stickers', editor);

    // The live preview shows the result.
    const after = await preview.screenshot();
    expect(after.toString('hex')).not.toBe(beforeLayout.toString('hex'));

    // Save: a new encrypted picture is uploaded and sent.
    const uploadsBefore = server.uploads.length;
    const postedBefore = server.posted.length;
    await page.getByTestId('collage-save').click();
    await expect(editor).toHaveCount(0, { timeout: 30_000 });
    expect(server.uploads.length).toBeGreaterThan(uploadsBefore);
    expect(server.posted.length).toBeGreaterThan(postedBefore);

    // The saved message is a real encrypted image.
    const sealed = server.posted[server.posted.length - 1];
    const opened = await openMessage(key, sealed);
    expect(opened.t).toBe('image');
    if (opened.t === 'image') {
      expect(opened.mime).toBe('image/jpeg');
      expect(opened.name).toContain('Collage');
    }

    // The new picture appears in the gallery.
    await expect(gallery.getByTestId('private-gallery-tile')).toHaveCount(4);
    await check(page, info, run, 'collage saved', gallery);

    done(run);
  });
});
