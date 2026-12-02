import { afterEach, describe, expect, it } from 'vitest';
import {
  gameShortcutId,
  gameShortcutMonogram,
  gameShortcutPath,
  gameShortcutRequest,
  musicShortcutRequest,
  pinAllGameShortcuts,
  pinGameShortcut,
  publishGameShortcuts,
} from './gameShortcut';
import type { ChatShortcutGame, ChatShortcutPluginInterface, ChatShortcutRequest } from './chatShortcut';

afterEach(() => {
  delete window.__jarvisChatShortcutMock;
});

describe('game and music shortcut requests', () => {
  it('opens exactly the game from its own id and page', () => {
    expect(gameShortcutId('family-cloud-hop')).toBe('game:family-cloud-hop');
    expect(gameShortcutPath('family-cloud-hop')).toBe('/family?tab=games&play=family-cloud-hop');
    expect(gameShortcutPath('a game/slug')).toBe('/family?tab=games&play=a%20game%2Fslug');
  });

  it('names the shortcut after the game and uses its art colour', () => {
    expect(
      gameShortcutRequest({
        slug: 'family-cloud-hop',
        title: 'Cloud Hop',
        art: { from: '#123456', to: '#654321' },
      }),
    ).toEqual({
      id: 'game:family-cloud-hop',
      label: 'Cloud Hop',
      path: '/family?tab=games&play=family-cloud-hop',
      color: '#123456',
      colorTo: '#654321',
      monogram: 'CH',
      emoji: '',
    });
  });

  it('sends the game emoji when it has one', () => {
    expect(
      gameShortcutRequest({
        slug: 'family-cloud-hop',
        title: 'Cloud Hop',
        emoji: '☁️',
        art: { from: '#123456', to: '#654321' },
      }),
    ).toMatchObject({ emoji: '☁️' });
  });

  it('still gives an arcade game a stable colour and initials', () => {
    const first = gameShortcutRequest({ slug: 'breakout', title: 'Breakout' });
    const again = gameShortcutRequest({ slug: 'breakout', title: 'Breakout' });
    expect(first).toEqual(again);
    expect(first.color).toMatch(/^#[0-9A-Fa-f]{6}$/);
    expect(first.monogram).toBe('BR');
  });

  it('pins Music on the media page', () => {
    expect(musicShortcutRequest()).toEqual({
      id: 'media:music',
      label: 'Music',
      path: '/media',
      color: '#0EA5E9',
      monogram: 'M',
    });
  });

  it('takes one or two letters and falls back to the slug', () => {
    expect(gameShortcutMonogram('Jubilee!', 'family-jubilee')).toBe('JU');
    expect(gameShortcutMonogram('Parable Party', 'family-good-word')).toBe('PP');
    expect(gameShortcutMonogram('', 'family-checkers')).toBe('FA');
  });

  it('prefers pinIcon and falls back for older APKs', async () => {
    const seen: ChatShortcutRequest[] = [];
    const plugin = {
      supported: async () => ({ supported: true }),
      pin: async () => ({ requested: true, updated: false }),
      pinIcon: async (request: ChatShortcutRequest) => {
        seen.push(request);
        return { requested: true, updated: false };
      },
      disable: async () => undefined,
    } satisfies ChatShortcutPluginInterface;
    await pinGameShortcut(plugin, musicShortcutRequest());
    expect(seen.map((r) => r.id)).toEqual(['media:music']);

    const older = {
      supported: async () => ({ supported: true }),
      pin: async (request: ChatShortcutRequest) => {
        seen.push(request);
        return { requested: true, updated: false };
      },
      disable: async () => undefined,
    } satisfies ChatShortcutPluginInterface;
    await pinGameShortcut(older, musicShortcutRequest());
    expect(seen.map((r) => r.id)).toEqual(['media:music', 'media:music']);
  });

  it('publishes the shelf with the art colours and play counts the launcher needs', async () => {
    const published: ChatShortcutGame[][] = [];
    window.__jarvisChatShortcutMock = {
      supported: async () => ({ supported: true }),
      pin: async () => ({ requested: false, updated: false }),
      publishGames: async ({ games }) => {
        published.push(games);
      },
      disable: async () => undefined,
    };
    await publishGameShortcuts([
      {
        slug: 'family-cloud-hop',
        title: 'Cloud Hop',
        emoji: '☁️',
        plays: 3,
        art: { from: '#123456', to: '#654321' },
      },
    ]);
    expect(published).toEqual([
      [
        {
          slug: 'family-cloud-hop',
          name: 'Cloud Hop',
          emoji: '☁️',
          color: '#123456',
          colorTo: '#654321',
          plays: 3,
        },
      ],
    ]);
  });

  it('stamps only the game just played with a local launch time', async () => {
    const published: ChatShortcutGame[][] = [];
    window.__jarvisChatShortcutMock = {
      supported: async () => ({ supported: true }),
      pin: async () => ({ requested: false, updated: false }),
      publishGames: async ({ games }) => {
        published.push(games);
      },
      disable: async () => undefined,
    };
    await publishGameShortcuts(
      [
        { slug: 'family-cloud-hop', title: 'Cloud Hop', plays: 1 },
        { slug: 'family-petal-swap', title: 'Petal Swap', plays: 2 },
      ],
      'family-petal-swap',
    );
    expect(published[0][0]).not.toHaveProperty('lastPlayed');
    expect(published[0][1]).toMatchObject({
      slug: 'family-petal-swap',
      lastPlayed: expect.any(Number),
    });
  });

  it('asks to pin every game the launcher does not already have', async () => {
    const asked: ChatShortcutGame[][] = [];
    const plugin = {
      supported: async () => ({ supported: true }),
      pin: async () => ({ requested: false, updated: false }),
      pinAll: async ({ games }: { games: ChatShortcutGame[] }) => {
        asked.push(games);
        return { total: games.length, missing: 1, requested: 1, skipped: 1 };
      },
      disable: async () => undefined,
    } satisfies ChatShortcutPluginInterface;

    const result = await pinAllGameShortcuts(plugin, [
      { slug: 'family-cloud-hop', title: 'Cloud Hop', emoji: '☁️', art: { from: '#123456', to: '#654321' } },
      { slug: 'family-petal-swap', title: 'Petal Swap' },
    ]);

    expect(asked[0].map((game) => game.slug)).toEqual(['family-cloud-hop', 'family-petal-swap']);
    expect(asked[0][0]).toMatchObject({ name: 'Cloud Hop', color: '#123456', colorTo: '#654321' });
    expect(result).toEqual({ total: 2, missing: 1, requested: 1, skipped: 1 });
  });

  it('reports nothing requested on an APK without pinAll', async () => {
    const plugin = {
      supported: async () => ({ supported: true }),
      pin: async () => ({ requested: false, updated: false }),
      disable: async () => undefined,
    } satisfies ChatShortcutPluginInterface;

    await expect(
      pinAllGameShortcuts(plugin, [{ slug: 'family-cloud-hop', title: 'Cloud Hop' }]),
    ).resolves.toEqual({ total: 1, missing: 1, requested: 0, skipped: 0 });
  });
});
