import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { EFFECTS, readEffect } from '../../lib/messageEffects';
import EffectSendButton from './EffectSendButton';
import { FAMILY_LOOK } from './looks';
import MessageBubble from './MessageBubble';

const now = () => Math.floor(Date.now() / 1000);

function bubble(id: string, sentAt: number, play?: boolean, kind: (typeof EFFECTS)[number]['kind'] = 'confetti') {
  return render(
    <MessageBubble look={FAMILY_LOOK} own={false} effect={{ kind, id, sentAt, play }}>
      hi
    </MessageBubble>,
  );
}

describe('a message sent with an effect', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.useRealTimers());

  it.each(EFFECTS.map((e) => e.kind))('%s plays its own animation once, and the bubble keeps saying it', (kind) => {
    vi.useFakeTimers();
    const first = bubble('room:1', now(), undefined, kind);
    expect(screen.getByTestId('reaction-animation').dataset.kind).toBe(kind);
    act(() => void vi.advanceTimersByTime(4000));
    expect(screen.queryByTestId('reaction-animation')).toBeNull();
    expect(screen.getByTestId('message-effect').dataset.effect).toBe(kind);
    first.unmount();
    bubble('room:1', now(), undefined, kind);
    expect(screen.queryByTestId('reaction-animation')).toBeNull();
    expect(screen.getByTestId('message-effect')).toBeTruthy();
  });

  it('the same message number in another conversation has a turn of its own', () => {
    bubble('room:1', now()).unmount();
    bubble('other:1', now());
    expect(screen.getByTestId('reaction-animation')).toBeTruthy();
  });

  it('an old message, or my own copy coming back, does not play', () => {
    bubble('room:2', now() - 2 * 86400).unmount();
    bubble('room:3', now(), false);
    expect(screen.queryByTestId('reaction-animation')).toBeNull();
  });

  it('an effect from a newer app is no effect', () => {
    expect(readEffect('snow')).toBeUndefined();
    expect(readEffect({ kind: 'hearts' })).toBeUndefined();
  });
});

describe('the send button', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const show = (props: Partial<Parameters<typeof EffectSendButton>[0]> = {}) => {
    const onSend = vi.fn();
    render(
      <EffectSendButton look={FAMILY_LOOK} effects onSend={onSend} label="Send message" className="" {...props}>
        go
      </EffectSendButton>,
    );
    return { onSend, button: screen.getByRole('button', { name: 'Send message' }) };
  };
  const hold = (button: HTMLElement) => {
    fireEvent.pointerDown(button, { button: 0 });
    act(() => void vi.advanceTimersByTime(500));
    fireEvent.pointerUp(button);
    fireEvent.click(button);
  };

  it('a tap sends without an effect', () => {
    const { onSend, button } = show();
    fireEvent.pointerDown(button, { button: 0 });
    fireEvent.pointerUp(button);
    fireEvent.click(button);
    act(() => void vi.advanceTimersByTime(1000));
    expect(onSend.mock.calls).toEqual([[]]);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('holding it offers the effects without sending, and picking one sends with it', () => {
    const { onSend, button } = show();
    hold(button);
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getAllByRole('menuitem')).toHaveLength(EFFECTS.length);
    fireEvent.click(screen.getByTestId('send-effect-fireworks'));
    expect(onSend.mock.calls).toEqual([['fireworks']]);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('works from the keyboard, and Escape or a tap elsewhere changes nothing', () => {
    const { onSend, button } = show();
    fireEvent.keyDown(button, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(screen.getByTestId('send-effect-hearts'));
    fireEvent.keyDown(document.activeElement as Element, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(screen.getByTestId('send-effect-confetti'));
    fireEvent.keyDown(document.activeElement as Element, { key: 'Escape' });
    expect(screen.queryByRole('menu')).toBeNull();
    fireEvent.contextMenu(button);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('menu')).toBeNull();
    expect(onSend).not.toHaveBeenCalled();
  });

  it('is a plain button where an effect cannot go along', () => {
    const { onSend, button } = show({ effects: false });
    hold(button);
    expect(screen.queryByRole('menu')).toBeNull();
    expect(onSend).toHaveBeenCalledTimes(1);
  });
});
