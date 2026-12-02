import { describe, expect, it } from 'vitest';
import {
  gameShortcutId,
  gameShortcutMonogram,
  gameShortcutPath,
  gameShortcutRequest,
  musicShortcutRequest,
  pinGameShortcut,
} from './gameShortcut';
import type { ChatShortcutPluginInterface, ChatShortcutRequest } from './chatShortcut';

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
});
