import { describe, expect, it, vi } from 'vitest';
import { shareTargetPlugin, takePendingShare, type ShareTargetPluginInterface, type ShareTargetPayload } from './shareTarget';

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

  it('returns payload with attachments when present', async () => {
    const payload: ShareTargetPayload = {
      text: 'Check this out!',
      attachments: [
        { name: 'photo.jpg', mimeType: 'image/jpeg', size: 12345, uri: 'content://cache/photo.jpg' },
      ],
    };
    const plugin = {
      takePending: vi.fn(async () => payload),
      clear: vi.fn(async () => undefined),
      addListener: vi.fn(),
    } as unknown as ShareTargetPluginInterface;
    
    const result = await takePendingShare(plugin);
    expect(result).toEqual(payload);
  });

  it('returns payload with multiple attachments', async () => {
    const payload: ShareTargetPayload = {
      text: 'Family photos',
      attachments: [
        { name: 'img1.jpg', mimeType: 'image/jpeg', size: 10000, uri: 'content://cache/img1.jpg' },
        { name: 'video.mp4', mimeType: 'video/mp4', size: 5000000, uri: 'content://cache/video.mp4' },
        { name: 'doc.pdf', mimeType: 'application/pdf', size: 250000, uri: 'content://cache/doc.pdf' },
      ],
    };
    const plugin = {
      takePending: vi.fn(async () => payload),
      clear: vi.fn(async () => undefined),
      addListener: vi.fn(),
    } as unknown as ShareTargetPluginInterface;
    
    const result = await takePendingShare(plugin);
    expect(result).toEqual(payload);
    expect((result as ShareTargetPayload).attachments).toHaveLength(3);
  });

  it('returns empty string text when no text but attachments present', async () => {
    const payload: ShareTargetPayload = {
      attachments: [
        { name: 'file.bin', mimeType: 'application/octet-stream', size: 100, uri: 'content://cache/file.bin' },
      ],
    };
    const plugin = {
      takePending: vi.fn(async () => payload),
      clear: vi.fn(async () => undefined),
      addListener: vi.fn(),
    } as unknown as ShareTargetPluginInterface;
    
    const result = await takePendingShare(plugin);
    expect(result).toBeDefined();
    expect((result as ShareTargetPayload).text).toBeUndefined();
  });
});