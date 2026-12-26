import { describe, expect, it } from 'vitest';
import { isPlainText, previewKind, textOf, whyNotShown } from './filePreview';
import { ARTIFACT_RE } from './artifactKinds';

const bytes = (...of: number[]) => new Uint8Array(of).buffer;
const utf8 = (text: string) => new TextEncoder().encode(text).slice().buffer;

describe('how a file is shown', () => {
  it('takes TypeScript for code and not for a video', () => {
    expect(previewKind('src/timer.ts')).toBe('unknown');
    expect(ARTIFACT_RE.test('src/timer.ts')).toBe(false);
    expect(previewKind('camera.m2ts')).toBe('video');
  });

  it('reads words in old and new letters and refuses what is no text', () => {
    expect(textOf(utf8('Grüße'))).toBe('Grüße');
    expect(textOf(bytes(0x47, 0x72, 0xfc, 0xdf, 0x65, 0x20, 0x61, 0x75, 0x73, 0x20, 0x64, 0x65, 0x6d))).toBe('Grüße aus dem');
    expect(textOf(bytes(0xff, 0xfe, 0x48, 0, 0x69, 0))).toBe('Hi');
    expect(textOf(bytes(1, 0, 2, 3))).toBeNull();
    expect(textOf(utf8(''))).toBe('');
  });

  it('only lets a text be edited that is written back unchanged', () => {
    expect(isPlainText(utf8('a sign for something lost: \uFFFD'))).toBe(true);
    expect(isPlainText(bytes(0x47, 0x72, 0xfc, 0xdf))).toBe(false);
    expect(isPlainText(bytes(0x50, 0x4b, 0))).toBe(false);
  });

  it('says what helps for files it can not show', () => {
    expect(whyNotShown('a/report.doc')).toContain('Word (.docx)');
    expect(whyNotShown('photo.HEIC')).toContain('.heic');
  });
});
