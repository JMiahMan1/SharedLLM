import { describe, expect, it } from 'vitest';
import { SOCIAL_CONFIRM_WORD, canConfirmPublish, publishGateLabels, publishGateReadableStyles } from './publishGate';

const preview = {
  preview_id: 'p1',
  confirm_token: 't1',
  payload_hash: 'h1',
  platform: 'instagram',
  status: 'preview' as const,
  confirmation_required: 'PUBLISH',
};

describe('social publish gate UI contract', () => {
  it('requires explicit PUBLISH confirmation before enabling publish', () => {
    expect(canConfirmPublish({ typedConfirmation: '', preview })).toBe(false);
    expect(canConfirmPublish({ typedConfirmation: 'publish', preview })).toBe(false);
    expect(canConfirmPublish({ typedConfirmation: 'yes', preview })).toBe(false);
    expect(canConfirmPublish({ typedConfirmation: 'PUBLISH', preview })).toBe(true);
    expect(canConfirmPublish({ typedConfirmation: ' PUBLISH ', preview })).toBe(true);
  });

  it('blocks confirm when there is no preview or when busy', () => {
    expect(canConfirmPublish({ typedConfirmation: 'PUBLISH', preview: null })).toBe(false);
    expect(canConfirmPublish({ typedConfirmation: 'PUBLISH', preview, busy: true })).toBe(false);
  });

  it('exposes clear, readable labels for the preview/confirm gate', () => {
    const labels = publishGateLabels();
    expect(labels.heading).toMatch(/preview/i);
    expect(labels.warning).toMatch(/nothing is published/i);
    expect(labels.confirmLabel).toContain(SOCIAL_CONFIRM_WORD);
    expect(labels.confirmButton).toMatch(/confirm publish/i);
  });

  it('keeps readability tokens >= 100% and supports 130% zoom targets', () => {
    // 100% baseline readable body text and >=44px tap targets; 130% users get larger text.
    expect(publishGateReadableStyles.baseFontPx).toBeGreaterThanOrEqual(16);
    expect(publishGateReadableStyles.largeFontPx).toBeGreaterThanOrEqual(20);
    expect(publishGateReadableStyles.minTapTargetPx).toBeGreaterThanOrEqual(44);
    expect(publishGateReadableStyles.maxLineLengthCh).toBeLessThanOrEqual(80);
    expect(Math.round(publishGateReadableStyles.baseFontPx * 1.3)).toBeGreaterThanOrEqual(20);
  });
});
