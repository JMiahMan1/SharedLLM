export const SOCIAL_CONFIRM_WORD = 'PUBLISH';

export type SocialPreview = {
  preview_id: string;
  confirm_token: string;
  payload_hash: string;
  platform: string;
  status: 'preview';
  confirmation_required: string;
};

export function canConfirmPublish(input: {
  typedConfirmation: string;
  preview?: SocialPreview | null;
  busy?: boolean;
}): boolean {
  if (input.busy) return false;
  if (!input.preview) return false;
  if (input.preview.status !== 'preview') return false;
  return input.typedConfirmation.trim() === SOCIAL_CONFIRM_WORD;
}

export function publishGateLabels() {
  return {
    heading: 'Preview before publishing',
    warning: 'Nothing is published until you type PUBLISH and confirm.',
    confirmLabel: `Type ${SOCIAL_CONFIRM_WORD} to confirm`,
    confirmButton: 'Confirm publish',
    previewButton: 'Create preview',
  };
}

// Readability tokens used by the social publish panel (100%/130% zoom-safe).
export const publishGateReadableStyles = {
  baseFontPx: 16,
  largeFontPx: 20,
  minTapTargetPx: 44,
  maxLineLengthCh: 72,
} as const;
