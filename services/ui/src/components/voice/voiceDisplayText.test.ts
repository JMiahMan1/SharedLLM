import { describe, expect, it } from 'vitest';
import { cleanVoiceDisplayText } from './voiceDisplayText';

describe('voice display text', () => {
  it('strips simple markdown from spoken replies', () => {
    expect(cleanVoiceDisplayText('It is **72°F** with *light rain*. Use `coat`.'))
      .toBe('It is 72°F with light rain. Use coat.');
  });

  it('leaves plain text untouched', () => {
    const text = 'The office is 21°C, and the meeting starts at 3:00.';
    expect(cleanVoiceDisplayText(text)).toBe(text);
  });

  it('does not mistake multiplication operators for emphasis', () => {
    const text = 'The answer is 2*3*4, or 2 * 3 * 4.';
    expect(cleanVoiceDisplayText(text)).toBe(text);
  });
});
