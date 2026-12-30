import { describe, expect, it, beforeEach } from 'vitest';
import { clearStagedShare, peekStagedShare, stageShare, takeStagedShare } from './shareTargetHandoff';
import type { ShareTargetAttachment } from '../../plugins/shareTarget';

describe('share target handoff', () => {
  beforeEach(() => {
    clearStagedShare();
  });

  it('stages text for a conversation and takes it once', () => {
    stageShare('room1', 'hello', []);
    const result = takeStagedShare('room1');
    expect(result?.text).toBe('hello');
    expect(result?.attachments).toEqual([]);
    expect(takeStagedShare('room1')).toBeNull();
  });

  it('stages attachments for a conversation', () => {
    const attachments: ShareTargetAttachment[] = [
      { name: 'photo.jpg', mimeType: 'image/jpeg', size: 12345, uri: 'content://cache/photo.jpg' },
    ];
    stageShare('room1', 'Check this out!', attachments);
    const result = takeStagedShare('room1');
    expect(result?.text).toBe('Check this out!');
    expect(result?.attachments).toEqual(attachments);
    expect(takeStagedShare('room1')).toBeNull();
  });

  it('stages multiple attachments', () => {
    const attachments: ShareTargetAttachment[] = [
      { name: 'img1.jpg', mimeType: 'image/jpeg', size: 10000, uri: 'content://cache/img1.jpg' },
      { name: 'video.mp4', mimeType: 'video/mp4', size: 5000000, uri: 'content://cache/video.mp4' },
    ];
    stageShare('room1', 'Family photos', attachments);
    const result = takeStagedShare('room1');
    expect(result?.text).toBe('Family photos');
    expect(result?.attachments).toHaveLength(2);
  });

  it('does not take content staged for a different conversation', () => {
    stageShare('room1', 'hello', []);
    expect(takeStagedShare('room2')).toBeNull();
    expect(takeStagedShare('room1')).toEqual({ text: 'hello', attachments: [] });
  });

  it('clears staged content on cancel', () => {
    stageShare('room1', 'hello', []);
    clearStagedShare();
    expect(peekStagedShare()).toBeNull();
  });

  it('ignores empty staging', () => {
    stageShare('', 'hello', []);
    stageShare('room1', '', []);
    expect(peekStagedShare()).toBeNull();
  });

  it('handles text only share', () => {
    stageShare('room1', 'Hello world', []);
    const result = takeStagedShare('room1');
    expect(result?.text).toBe('Hello world');
    expect(result?.attachments).toEqual([]);
  });

  it('handles attachment-only share', () => {
    const attachments: ShareTargetAttachment[] = [
      { name: 'file.pdf', mimeType: 'application/pdf', size: 250000, uri: 'content://cache/file.pdf' },
    ];
    stageShare('room1', undefined, attachments);
    const result = takeStagedShare('room1');
    expect(result?.text).toBeUndefined();
    expect(result?.attachments).toEqual(attachments);
  });
});