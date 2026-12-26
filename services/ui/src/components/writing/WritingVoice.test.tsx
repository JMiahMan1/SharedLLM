import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import WritingVoice from './WritingVoice';

const getWritingVoice = vi.fn();
const saveWritingVoice = vi.fn();
const deleteWritingVoice = vi.fn();
const learnWritingVoice = vi.fn();

vi.mock('../../lib/writingHelp', () => ({
  getWritingVoice: (...args: unknown[]) => getWritingVoice(...args),
  saveWritingVoice: (...args: unknown[]) => saveWritingVoice(...args),
  deleteWritingVoice: (...args: unknown[]) => deleteWritingVoice(...args),
  learnWritingVoice: (...args: unknown[]) => learnWritingVoice(...args),
  writingVoiceError: (e: unknown, fb: string) => (e as { message?: string })?.message || fb,
}));

describe('WritingVoice', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    getWritingVoice.mockResolvedValue({ enabled: false, description: '' });
    saveWritingVoice.mockResolvedValue({ enabled: true, description: 'Short and warm.' });
    deleteWritingVoice.mockResolvedValue(undefined);
    learnWritingVoice.mockResolvedValue({ ok: true, draft: 'You usually write short, warm notes.', samples_used: 8 });
  });

  it('opens the panel and shows the controls', async () => {
    render(<WritingVoice />);
    fireEvent.click(screen.getByRole('button', { name: /My way of writing/i }));
    expect(await screen.findByRole('dialog', { name: /My way of writing/i })).toBeTruthy();
    expect(screen.getByRole('switch', { name: /Use my way of writing/i })).toBeTruthy();
    expect(screen.getByLabelText(/Your description/i)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Learn from my sent mail/i })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Save' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Delete' })).toBeTruthy();
  });

  it('loads the saved voice and saves only when asked', async () => {
    getWritingVoice.mockResolvedValue({ enabled: true, description: 'Kind and clear.' });
    render(<WritingVoice />);
    fireEvent.click(screen.getByRole('button', { name: /My way of writing/i }));

    const field = await screen.findByLabelText(/Your description/i) as HTMLTextAreaElement;
    expect(field.value).toBe('Kind and clear.');
    expect(screen.getByRole('switch', { name: /Use my way of writing/i }).getAttribute('aria-checked')).toBe('true');

    fireEvent.change(field, { target: { value: 'Kind and very clear.' } });
    expect(saveWritingVoice).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(saveWritingVoice).toHaveBeenCalledWith({
      enabled: true,
      description: 'Kind and very clear.',
    }));
    expect(await screen.findByText('Saved.')).toBeTruthy();
  });

  it('learn fills a draft but does not save it', async () => {
    render(<WritingVoice />);
    fireEvent.click(screen.getByRole('button', { name: /My way of writing/i }));
    await screen.findByLabelText(/Your description/i);

    fireEvent.click(screen.getByRole('button', { name: /Learn from my sent mail/i }));
    expect(await screen.findByDisplayValue('You usually write short, warm notes.')).toBeTruthy();
    expect(saveWritingVoice).not.toHaveBeenCalled();
    expect(screen.getByText(/Draft ready/)).toBeTruthy();
  });

  it('deletes the writing voice', async () => {
    getWritingVoice.mockResolvedValue({ enabled: true, description: 'Something.' });
    render(<WritingVoice />);
    fireEvent.click(screen.getByRole('button', { name: /My way of writing/i }));
    await screen.findByDisplayValue('Something.');

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(deleteWritingVoice).toHaveBeenCalled());
    expect(await screen.findByText('Deleted.')).toBeTruthy();
  });
});
