import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import RingBandOverlay, {
  TALKER_MIN_WIDTH,
  resolveRingBandState,
  talkerLevelWidth,
} from './RingBandOverlay';

describe('RingBandOverlay', () => {
  it('uses the hassmic state priority order', () => {
    const everySignal = {
      muted: true,
      ringingAlarm: true,
      dropInConnected: true,
      dropInRinging: true,
      listening: true,
      thinking: true,
      speaking: true,
      dnd: true,
    };

    expect(resolveRingBandState(everySignal)).toBe('muted');
    expect(resolveRingBandState({ ...everySignal, muted: false })).toBe('ringing_alarm');
    expect(resolveRingBandState({
      muted: false,
      ringingAlarm: false,
      dropInConnected: true,
      dropInRinging: true,
      listening: true,
      thinking: true,
      speaking: true,
      dnd: true,
    })).toBe('drop_in_connected');
    expect(resolveRingBandState({
      muted: false,
      ringingAlarm: false,
      dropInConnected: false,
      dropInRinging: true,
      listening: true,
      thinking: true,
      speaking: true,
      dnd: true,
    })).toBe('drop_in_ringing');
    expect(resolveRingBandState({
      muted: false,
      ringingAlarm: false,
      dropInConnected: false,
      dropInRinging: false,
      listening: true,
      thinking: true,
      speaking: true,
      dnd: true,
    })).toBe('listening');
    expect(resolveRingBandState({
      muted: false,
      ringingAlarm: false,
      dropInConnected: false,
      dropInRinging: false,
      listening: false,
      thinking: true,
      speaking: true,
      dnd: true,
    })).toBe('thinking');
    expect(resolveRingBandState({
      muted: false,
      ringingAlarm: false,
      dropInConnected: false,
      dropInRinging: false,
      listening: false,
      thinking: false,
      speaking: true,
      dnd: true,
    })).toBe('speaking');
    expect(resolveRingBandState({ dnd: true })).toBe('dnd');
    expect(resolveRingBandState({})).toBe('idle');
  });

  it('exposes the effective state for clean UI tests', () => {
    render(<RingBandOverlay muted ringingAlarm dropInConnected listening />);

    expect(screen.getByRole('status', { hidden: true })).toHaveAttribute('data-ring-state', 'muted');
  });

  it('scales the live talker bar smoothly from -50 to -20 dBFS', () => {
    expect(talkerLevelWidth(-60)).toBe(TALKER_MIN_WIDTH);
    expect(talkerLevelWidth(-50)).toBe(TALKER_MIN_WIDTH);
    expect(talkerLevelWidth(-35)).toBeCloseTo(0.525, 4);
    expect(talkerLevelWidth(-20)).toBe(1);
    expect(talkerLevelWidth(-10)).toBe(1);

    const { rerender } = render(<RingBandOverlay listening levelDbfs={-50} />);
    const band = screen.getByRole('status');
    expect(band).toHaveAttribute('data-ring-state', 'listening');
    expect(band).toHaveAttribute('data-talker-width', TALKER_MIN_WIDTH.toFixed(4));

    rerender(<RingBandOverlay listening levelDbfs={-20} />);
    expect(screen.getByRole('status')).toHaveAttribute('data-talker-width', '1.0000');
  });
});
