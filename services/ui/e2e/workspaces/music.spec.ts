import { expect, test, type Page } from '@playwright/test';
import { enlargeText, findCutText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';
import { mockHome } from '../fixtures/homeMocks';

const SPACE = {
  id: 'song', display_name: 'Coming Home', local_path: 'song', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/song', available: true,
};
const WORDS = '[Verse 1]\nI took my share and I walked away\nSpent it all on a brighter day\n\n[Chorus]\nI am coming home, I am coming home\nNo more wandering on my own';

/** Four seconds of sound that swells, so that its shape can be seen. */
function wave(seconds = 4): Buffer {
  const rate = 8000;
  const data = Buffer.alloc(44 + seconds * rate * 2);
  data.write('RIFF', 0); data.writeUInt32LE(36 + seconds * rate * 2, 4); data.write('WAVEfmt ', 8); data.writeUInt32LE(16, 16);
  data.writeUInt16LE(1, 20); data.writeUInt16LE(1, 22); data.writeUInt32LE(rate, 24); data.writeUInt32LE(rate * 2, 28);
  data.writeUInt16LE(2, 32); data.writeUInt16LE(16, 34); data.write('data', 36); data.writeUInt32LE(seconds * rate * 2, 40);
  for (let i = 0; i < seconds * rate; i += 1) data.writeInt16LE(Math.round(Math.sin(i / 6) * 20000 * Math.abs(Math.sin(i / 2600))), 44 + i * 2);
  return data;
}

const STEPS = `How assets/coming-home.wav was made

1. A new song: assets/coming-home.wav

   Asked for: warm acoustic folk ballad with close three-part vocal harmonies
   Beats a minute: 86
   Key: D major

   Words:
${WORDS.split('\n').map((line) => `   ${line}`).join('\n')}

   To make it again: POST /api/studio/music/song
   {"workspace_id": "<this workspace>", "prompt": "warm acoustic folk ballad with close three-part vocal harmonies", "seconds": 200, "name": "coming-home"}
`;

const PODCAST = {
  kind: 'audio', path: 'assets/porch-talk-2.wav', made_at: '2026-12-25T18:00:00Z', details: {
    duration_s: 4, takes: 3, lyrics: 'Ann: Welcome to the porch.', parts: { path: 'assets/podcast-parts/porch-talk.flac' },
    voices: { Ann: 'A warm, thoughtful woman in her thirties.', 'Grandfather Bartholomew': 'An old man with a deep, weathered voice.' },
    lines: [
      { music: 'assets/coming-home.wav', from_s: 0, to_s: 14, under: true, start_s: 0, end_s: 1 },
      { speaker: 'Ann', text: 'Welcome to the porch. Tonight we talk about a song that found its way home after many years.', start_s: 1, end_s: 2, words: 18, heard: 16, missing: ['porch', 'years'] },
      { speaker: 'Grandfather Bartholomew', text: '(laugh) It took its time.', how: 'amused', start_s: 2, end_s: 3, words: 5, heard: 5 },
    ],
  },
};
const SCORE = {
  title: 'Coming home', key: 'G', bpm: 82, names: ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'], starts: [0, 16, 32, 48],
  changes: [[[0, 7, '']], [[0, 2, ''], [2, 4, 'm7']], []], sections: { 0: 'Verse 1' },
  notes: [{ start: 0, stop: 4, pitch: 62, text: 'I', word: 0 }, { start: 4, stop: 8, pitch: 64, text: 'took', word: 1 }, { start: 16, stop: 20, pitch: 67, text: 'share', word: 2 }],
};

test.setTimeout(60_000);

async function openMusic(page: Page) {
  const asked: { path: string; body: Record<string, unknown> }[] = [];
  const state = {
    songs: [
      { kind: 'audio', path: 'assets/coming-home.wav', made_at: '2026-12-25T20:00:00Z', prompt: 'warm acoustic folk ballad with close three-part vocal harmonies', details: { duration_s: 4, bpm: 86, key: 'D major', lyrics: WORDS } },
      { kind: 'audio', path: 'assets/coming-home-backing-vocals-with-a-very-long-name-that-somebody-gave-it.wav', made_at: '2026-12-25T19:00:00Z', details: { duration_s: 200 } },
      PODCAST,
    ] as Record<string, unknown>[],
    sheets: [{ kind: 'sheets', path: 'sheets/coming-home', made_at: '2026-12-25T21:00:00Z', details: { files: ['chords.html', 'song.json'], edited: true, source: 'assets/coming-home.wav', key: 'G', bpm: 82, chords: ['G', 'D', 'Em7', 'Csus2', 'Em', 'Cmaj7', 'C', 'Bm', 'Gsus4', 'Dsus4'], tune_on_pitch_percent: 79, beats_with_the_written_chord_percent: 97, warnings: ['12 of 40 words could not be heard clearly, so they may stand in the wrong place. Check that the lyrics are what is sung.'] } }] as Record<string, unknown>[],
    making: [{ id: 'job00001', status: 'queued', path: 'assets/coming-home-strings.wav', position: 2 }] as Record<string, unknown>[],
  };
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({ json: { status: 'SUCCESS', entries: [] } }));
  await page.route('**/api/workspaces/files/raw', (route) => (route.request().postData()?.includes('song.json') ? route.fulfill({ json: SCORE }) : route.request().postData()?.includes('.html')
    ? route.fulfill({ body: `<!DOCTYPE html><html lang=en><body><h1>${route.request().postData()?.includes('chords') ? 'Words with chords' : 'Five lines'}</h1><script>document.body.textContent = 'a script ran'</script></body></html>`, contentType: 'text/html' })
    : route.fulfill({ body: wave(), contentType: 'audio/wav' })));
  await page.route('**/api/workspaces/song/integrations', (route) => route.fulfill({ json: { workspace_id: 'song', alpaca: {}, curator: {}, services: [] } }));
  await page.route('**/api/studio/profile**', (route) => route.fulfill({ json: { stack: 'unknown', commands: {} } }));
  await page.route('**/api/studio/assets**', (route) => route.fulfill({ json: { assets: [], updated_at: null } }));
  await page.route('**/api/studio/assets/narration', (route) => {
    asked.push({ path: 'narration', body: route.request().postDataJSON() as Record<string, unknown> });
    return route.fulfill({ json: { ok: true, job: { id: 'job00003', status: 'queued', path: 'assets/on-the-porch.wav' } } });
  });
  await page.route('**/api/studio/music/*', (route) => {
    const path = route.request().url().split('/').pop() ?? '';
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (path === 'list') return route.fulfill({ json: state });
    if (path === 'steps') return route.fulfill({ json: { text: STEPS } });
    asked.push({ path, body });
    if (path === 'forget') state.making = [];
    if (path === 'mix') return route.fulfill({ json: { ok: true, kind: 'audio', path: 'assets/mix.mp3' } });
    return route.fulfill({ json: { ok: true, job: { id: 'job00002', status: 'queued', path: 'assets/new.wav' } } });
  });
  await page.goto('/workspaces?select=song');
  await expect(page.getByTestId('workspace-ide')).toBeVisible({ timeout: 20_000 });
  const more = page.getByRole('button', { name: 'More in this workspace' });
  if (await more.isVisible()) await more.click();
  await page.getByRole('button', { name: /^Tools/ }).or(page.getByTitle(/^Tools/)).filter({ visible: true }).first().click();
  await page.getByRole('button', { name: /Music studio/ }).click();
  const studio = page.getByTestId('music-studio');
  await expect(studio).toBeVisible();
  return { studio, asked };
}

async function looksRight(page: Page) {
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(page.getByTestId('music-studio'));
  // A closed choice shows the start of a long name; its list shows all of it.
  expect((await page.evaluate(findCutText)).filter((found) => !found.startsWith('choice cut'))).toEqual([]);
}

test('writes a song with my own words', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await expect(studio.getByText('Waiting, 1 before it')).toBeVisible();
  await snap(page, info, 'songs');
  await looksRight(page);
  await studio.getByRole('button', { name: 'New song' }).click();
  await studio.getByLabel('Name').fill('Coming Home');
  await studio.getByRole('button', { name: 'Folk with harmonies' }).click();
  await studio.getByRole('textbox', { name: 'Words' }).fill(WORDS);
  await snap(page, info, 'new-song');
  await looksRight(page);
  await studio.getByRole('button', { name: 'Make the song' }).click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].path).toBe('song');
  expect(asked[0].body).toMatchObject({ workspace_id: 'song', name: 'Coming Home', lyrics: WORDS, seconds: 180 });
  await studio.getByRole('button', { name: 'Take Coming home strings off the list' }).click();
  await expect(studio.getByTestId('song-order')).toHaveCount(0);
});

test('plays a song, and has a marked part sung again', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await studio.getByRole('button', { name: /^Coming home 0:04/ }).click();
  await expect(studio.getByTestId('song-words')).toContainText('No more wandering');
  await expect(studio.getByRole('button', { name: 'Play Coming home' })).toBeVisible();
  await expect(studio.getByRole('slider', { name: 'Position in the song' })).toHaveAttribute('aria-valuetext', '0:00 of 0:04');
  await snap(page, info, 'song');
  await looksRight(page);
  await studio.getByRole('tab', { name: 'Redo a part' }).click();
  await expect(studio.getByRole('button', { name: 'Redo this part' })).toBeDisabled();
  const shape = studio.getByRole('slider', { name: 'Position in the song' });
  await shape.scrollIntoViewIfNeeded();
  const box = await shape.boundingBox();
  if (!box) throw new Error('the song has no shape');
  await page.mouse.move(box.x + box.width * 0.25, box.y + 30);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.75, box.y + 30, { steps: 5 });
  await page.mouse.up();
  await expect(studio.getByTestId('marked-part')).toBeVisible();
  await snap(page, info, 'part');
  await studio.getByRole('button', { name: 'Redo this part' }).click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].body).toMatchObject({ change: 'section', path: 'assets/coming-home.wav', lyrics: WORDS });
  expect(asked[0].body.from_s).toBeCloseTo(1, 0);
  expect(asked[0].body.to_s).toBeCloseTo(3, 0);
});

test('tells how a song was made', async ({ page }, info) => {
  const { studio } = await openMusic(page);
  await studio.getByRole('button', { name: /^Coming home 0:04/ }).click();
  await studio.getByRole('tab', { name: 'How it was made' }).click();
  await expect(studio.getByTestId('song-steps')).toContainText('To make it again: POST /api/studio/music/song');
  await snap(page, info, 'steps');
  await looksRight(page);
  await enlargeText(page, 1.3);
  await looksRight(page);
  const saved = page.waitForEvent('download');
  await studio.getByRole('button', { name: 'Save as a file' }).click();
  expect((await saved).suggestedFilename()).toContain('how it was made');
});

test('mixes two sounds into an MP3', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await studio.getByRole('button', { name: /^Coming home 0:04/ }).click();
  await studio.getByRole('tab', { name: 'Mix and export' }).click();
  const desk = studio.getByTestId('mix-desk');
  await desk.getByRole('button', { name: 'Add a track' }).click();
  await expect(desk.getByTestId('mix-track')).toHaveCount(2);
  await desk.getByRole('button', { name: 'Cut, move, sound' }).last().click();
  await desk.getByLabel('Starts at (s)').fill('2.5');
  await desk.getByLabel('File').selectOption('mp3');
  await snap(page, info, 'mix');
  await looksRight(page);
  await enlargeText(page, 1.3);
  await looksRight(page);
  await desk.getByRole('button', { name: 'Mix', exact: true }).click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].body).toMatchObject({ format: 'mp3', name: 'Coming home mix' });
  expect((asked[0].body.tracks as { start_s: number }[])[1].start_s).toBe(2.5);
});

test('shows the chords and notes of a song, and writes new ones', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await studio.getByRole('button', { name: /^Coming home 0:04/ }).click();
  await studio.getByRole('tab', { name: 'Chords and notes' }).click();
  await expect(studio.getByTestId('song-sheet')).toContainText('Key G | 82 beats a minute');
  await expect(studio.getByTestId('song-sheet')).toContainText('the tune fits 79 % of the singing');
  await snap(page, info, 'sheets');
  await looksRight(page);
  await studio.getByRole('button', { name: 'Words and chords' }).click();
  const sheet = page.getByRole('dialog', { name: 'Words and chords' });
  await expect(sheet.frameLocator('iframe').getByRole('heading', { name: 'Words with chords' })).toBeVisible();
  await expect(sheet.getByRole('button', { name: 'Print' })).toBeVisible();
  await snap(page, info, 'sheet-page');
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  await expect(studio).toBeVisible();
  await studio.getByRole('button', { name: 'Write chords and notes' }).click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].body).toEqual({ workspace_id: 'song', path: 'assets/coming-home.wav', change: 'sheets', lyrics: WORDS });
  await enlargeText(page, 1.3);
  await looksRight(page);
});

test('records a podcast of two people', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await studio.getByRole('button', { name: 'New podcast' }).click();
  const talk = studio.getByTestId('new-talk');
  await talk.getByLabel('Name').first().fill('On the porch');
  const guest = talk.getByTestId('talk-voice').nth(1);
  await guest.getByLabel('Name').fill('Tessa');
  await guest.getByRole('combobox', { name: 'Voice' }).selectOption('Older woman, kind');
  const words = talk.getByRole('textbox', { name: 'What they say' });
  const record = talk.getByRole('button', { name: 'Record it' });
  await words.fill('Welcome to the porch.');
  await expect(talk.getByRole('alert')).toContainText('must begin with a name');
  await expect(record).toBeDisabled();
  await words.fill('Host: Welcome to the porch.\nTessa (amused): (laugh) Thank you!');
  await snap(page, info, 'new-podcast');
  await looksRight(page);
  await enlargeText(page, 1.3);
  await looksRight(page);
  await record.click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].body).toMatchObject({ workspace_id: 'song', name: 'On the porch', text: 'Host: Welcome to the porch.\nTessa (amused): (laugh) Thank you!' });
  expect(Object.keys(asked[0].body.voices as object)).toEqual(['Host', 'Tessa']);
  expect((asked[0].body.voices as Record<string, string>).Tessa).toContain('kind old woman');
  await expect(talk).toHaveCount(0);
});

test('changes a podcast line by line, and only new lines are spoken', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await studio.getByRole('button', { name: /^Porch talk 2/ }).click();
  await studio.getByRole('tab', { name: 'Edit the podcast' }).click();
  const lines = studio.getByTestId('talk-line');
  await expect(lines).toHaveCount(3);
  await expect(studio.getByRole('button', { name: 'Make the changed podcast' })).toBeDisabled();
  await expect(lines.nth(1)).toContainText('16 of 18 words can be made out. Not clear: porch, years.');
  await snap(page, info, 'podcast-lines');
  await looksRight(page);
  await lines.nth(1).getByRole('button', { name: 'Play line 2' }).click();
  await expect(lines.nth(1).getByRole('button', { name: 'Play line 2' })).toBeVisible({ timeout: 10_000 }); // it ends by itself
  await lines.nth(1).getByRole('textbox', { name: 'Words' }).fill('Welcome back.');
  await lines.nth(2).getByRole('button', { name: 'Say it again' }).click();
  await expect(studio.getByRole('status').last()).toHaveText('2 of 2 lines will be spoken.');
  await lines.nth(2).getByRole('button', { name: 'Add music after line 3' }).click();
  await lines.nth(3).getByLabel('To second').fill('12.5');
  await lines.nth(3).getByRole('button', { name: 'Add words after line 4' }).click();
  await expect(studio.getByRole('status').last()).toHaveText('Line 5 has no words.');
  await lines.nth(4).getByRole('textbox', { name: 'Words' }).fill('Good night.');
  await lines.nth(4).getByRole('button', { name: 'Move line 5 up' }).click();
  await enlargeText(page, 1.3);
  await looksRight(page);
  await snap(page, info, 'podcast-changed');
  await studio.getByRole('button', { name: 'Make the changed podcast' }).click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].path).toBe('narration');
  expect(asked[0].body).toEqual({
    workspace_id: 'song', path: 'assets/porch-talk-2.wav', name: 'porch-talk', takes: 3, again: [3], voices: PODCAST.details.voices,
    text: '[Music: assets/coming-home.wav 0:00-0:14 under]\nAnn: Welcome back.\nGrandfather Bartholomew (amused): (laugh) It took its time.\nGrandfather Bartholomew: Good night.\n[Music: assets/coming-home.wav 0:00-0:12.5]',
  });
});

test('changes chords, notes and words of sheet music', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await studio.getByRole('button', { name: /^Coming home 0:04/ }).click();
  await studio.getByRole('tab', { name: 'Chords and notes' }).click();
  await studio.getByRole('button', { name: 'Change chords, notes and words' }).click();
  const editor = page.getByTestId('edit-sheets');
  const bars = editor.getByTestId('sheet-bar');
  await expect(bars).toHaveCount(3);
  await expect(editor.getByRole('button', { name: 'Write it anew' })).toBeDisabled();
  await bars.nth(1).getByLabel('Chords').fill('D7 Em');
  await editor.getByRole('button', { name: 'Notes of bar 1' }).click();
  await editor.getByRole('group', { name: 'Height of note 1' }).getByRole('button', { name: 'Higher' }).click();
  await expect(editor.getByRole('group', { name: 'Height of note 1' })).toContainText('D#4');
  await editor.getByRole('group', { name: 'Length of note 1' }).getByRole('button', { name: 'Longer' }).click();
  await expect(page.getByText('another note is next to it')).toBeVisible();
  await editor.getByRole('button', { name: 'Add a note' }).click();
  await editor.getByLabel('Note 3, words').fill('my');
  await editor.getByRole('button', { name: 'All higher', exact: true }).click();
  await editor.getByRole('button', { name: 'Play bar 1' }).click();
  await expect(editor.getByRole('button', { name: 'Play bar 1' })).toBeVisible({ timeout: 10_000 });
  await snap(page, info, 'edit-sheets');
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(editor);
  await enlargeText(page, 1.3);
  await expectNoHorizontalOverflow(page);
  expect((await page.evaluate(findCutText)).filter((found) => !found.startsWith('choice cut'))).toEqual([]);
  await editor.getByRole('button', { name: 'Write it anew' }).click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0]).toEqual({ path: 'sheets', body: {
    workspace_id: 'song', path: 'sheets/coming-home', transpose: 1, bars: { 2: 'D7 Em' },
    notes: [{ start: 0, stop: 4, pitch: 63, text: 'I', word: 0 }, { start: 4, stop: 8, pitch: 64, text: 'took', word: 1 }, { start: 8, stop: 12, pitch: 64, text: 'my', word: null }, { start: 16, stop: 20, pitch: 67, text: 'share', word: 2 }],
  } });
  await expect(editor).toHaveCount(0);
  await studio.getByRole('button', { name: 'Change chords, notes and words' }).click();
  await editor.getByRole('button', { name: 'Back to how it was heard' }).click();
  await page.getByRole('button', { name: 'Take them back' }).click();
  await expect.poll(() => asked.length).toBe(2);
  expect(asked[1].body).toEqual({ workspace_id: 'song', path: 'sheets/coming-home', undo: true });
});

test('orders several versions in a chosen key', async ({ page }, info) => {
  const { studio, asked } = await openMusic(page);
  await studio.getByRole('button', { name: 'New song' }).click();
  await studio.getByRole('button', { name: 'Hymn' }).click();
  await studio.getByRole('radio', { name: 'Write words for me' }).click();
  await studio.getByLabel('Versions').selectOption('3');
  await studio.getByText('Key, tempo and seed').click();
  await studio.getByLabel('Key').selectOption('Eb major');
  await studio.getByLabel('Beats a minute').fill('72');
  await snap(page, info, 'versions');
  await looksRight(page);
  await studio.getByRole('button', { name: 'Make the song' }).click();
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].body).toMatchObject({ versions: 3, key: 'Eb major', bpm: 72, lyrics: 'auto' });
  expect(asked[0].body).not.toHaveProperty('seed');
});
