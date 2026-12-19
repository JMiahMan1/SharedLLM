import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import AlarmContentEditor from './AlarmContentEditor';
import {
  MAX_CONTENT_ITEMS,
  MAX_TTS_TEXT_LEN,
  contentError,
  contentLabel,
  newContentItem,
  preparedContent,
} from '../../lib/alarmContent';
import type { AlarmContentItem } from '../../types/api';

/** The editor is controlled: this is the parent form holding the list. */
function Editor({ initial, onChange }: { initial: AlarmContentItem[]; onChange?: (items: AlarmContentItem[]) => void }) {
  const [items, setItems] = useState(initial);
  return (
    <AlarmContentEditor
      items={items}
      onChange={(next) => {
        setItems(next);
        onChange?.(next);
      }}
    />
  );
}

describe('AlarmContentEditor', () => {
  it('adds a kind, keeps the order, and removes it again', () => {
    const onChange = vi.fn<(items: AlarmContentItem[]) => void>();
    render(<Editor initial={[{ kind: 'weather' }]} onChange={onChange} />);

    fireEvent.click(screen.getByRole('button', { name: /calendar/i }));
    expect(onChange).toHaveBeenLastCalledWith([{ kind: 'weather' }, { kind: 'calendar' }]);

    fireEvent.click(screen.getByRole('button', { name: /move weather later/i }));
    expect(onChange).toHaveBeenLastCalledWith([{ kind: 'calendar' }, { kind: 'weather' }]);

    fireEvent.click(screen.getByRole('button', { name: /remove weather/i }));
    expect(onChange).toHaveBeenLastCalledWith([{ kind: 'calendar' }]);
  });

  it('edits a custom message and refuses an empty one', () => {
    const onChange = vi.fn<(items: AlarmContentItem[]) => void>();
    render(<Editor initial={[{ kind: 'tts', text: '' }]} onChange={onChange} />);

    fireEvent.change(screen.getByLabelText('Message to speak'), {
      target: { value: 'Time to get up' },
    });
    expect(onChange).toHaveBeenLastCalledWith([{ kind: 'tts', text: 'Time to get up' }]);
    expect(contentError([{ kind: 'tts', text: '   ' }])).toBe('Write the message the alarm should speak.');
    expect(contentError([{ kind: 'tts', text: 'x'.repeat(MAX_TTS_TEXT_LEN + 1) }]))
      .toBe(`A custom message can be at most ${MAX_TTS_TEXT_LEN} characters.`);
  });

  it('refuses more items than Execution accepts', () => {
    const items: AlarmContentItem[] = Array.from({ length: MAX_CONTENT_ITEMS + 1 }, () => ({ kind: 'funny' }));
    expect(contentError(items)).toBe(`An alarm can have at most ${MAX_CONTENT_ITEMS} items.`);
  });

  it('labels items the way the ringing screens show them', () => {
    expect(contentLabel({ kind: 'weather' })).toBe('Weather');
    expect(contentLabel({ kind: 'chime', sound: 'classic_alarm' })).toContain('Chime');
    expect(contentLabel({ kind: 'music', query: 'Morning Coffee' })).toBe('Music (Morning Coffee)');
    expect(contentLabel({ kind: 'tts', text: ' Hello ' })).toBe('Custom message (Hello)');
    expect(newContentItem('chime')).toEqual({ kind: 'chime', sound: 'classic_alarm' });
  });

  it('drops a half-filled music query so nothing empty is sent', () => {
    expect(preparedContent([{ kind: 'music', query: '   ' }])).toEqual([{ kind: 'music' }]);
    expect(preparedContent([{ kind: 'music', query: ' Jazz ' }])).toEqual([{ kind: 'music', query: 'Jazz' }]);
    expect(preparedContent([{ kind: 'tts', text: '  Hi  ' }])).toEqual([{ kind: 'tts', text: 'Hi' }]);
  });

  it('says what an empty experience does', () => {
    render(<AlarmContentEditor items={[]} onChange={() => {}} />);
    expect(screen.getByText(/this alarm rings the classic way/i)).toBeInTheDocument();
  });
});
