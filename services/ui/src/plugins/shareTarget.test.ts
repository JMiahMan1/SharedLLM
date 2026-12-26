import { describe, expect, it, vi } from 'vitest';
import { shareTargetPlugin, takePendingShare, type ShareTargetPluginInterface } from './shareTarget';

describe('share target plugin wrapper', () => {
  it('is absent on the web', async () => {
    expect(shareTargetPlugin()).toBeNull();
    expect(await takePendingShare()).toBeNull();
  });

  it('reads a pending share once', async () => {
    const plugin = {
      takePending: vi.fn(async () => ({ text: 'https://example.com/a' })),
      clear: vi.fn(async () => undefined),
      addListener: vi.fn(),
    } as unknown as ShareTargetPluginInterface;
    expect(await takePendingShare(plugin)).toBe('https://example.com/a');
  });

  it('returns null when there is no pending share', async () => {
    const plugin = {
      takePending: vi.fn(async () => ({ text: '' })),
      clear: vi.fn(async () => undefined),
      addListener: vi.fn(),
    } as unknown as ShareTargetPluginInterface;
    expect(await takePendingShare(plugin)).toBeNull();
  });

  it('returns null when the plugin is missing on an older app', async () => {
    const plugin = {
      takePending: vi.fn(async () => { throw new Error('not implemented'); }),
      clear: vi.fn(async () => undefined),
      addListener: vi.fn(),
    } as unknown as ShareTargetPluginInterface;
    expect(await takePendingShare(plugin)).toBeNull();
  });
});
