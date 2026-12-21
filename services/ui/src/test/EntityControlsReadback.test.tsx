/**
 * A control's change sticks only when the hub says it did.
 *
 * A failed service call puts the control back to what the hub reports and says why on the row, so a
 * toggle never looks like it worked when the hub refused it.
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { ToggleControl, SelectControl } from '../components/dashboards/EntityControls';
import type { HubEntity } from '../lib/dashboards';
import { server } from './setup';

vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }));

const lamp = (over: Partial<HubEntity> = {}): HubEntity => ({
  entity_id: 'switch.porch_lamp',
  domain: 'switch',
  name: 'Porch Lamp',
  state: 'off',
  attributes: {},
  ...over,
}) as HubEntity;

describe('an entity control', () => {
  it('rolls back and says why when the hub refuses the change', async () => {
    server.use(http.post('/execute/ha_service', () => HttpResponse.json(
      { status: 'FAILURE', message: 'The Porch Lamp did not answer' }, { status: 200 })));
    const onChanged = vi.fn();
    render(<ToggleControl entity={lamp()} onChanged={onChanged} />);
    const toggle = screen.getByRole('switch', { name: 'Toggle Porch Lamp' });
    expect(toggle).toHaveAttribute('aria-checked', 'false');

    await userEvent.click(toggle);

    // The row names the hub's reason, and the switch is back to the state the hub reports.
    expect(await screen.findByRole('alert')).toHaveTextContent('The Porch Lamp did not answer');
    await waitFor(() => expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'false'));
    expect(onChanged).toHaveBeenCalled();
  });

  it('keeps the new state when the hub takes it, and clears an earlier failure', async () => {
    let refuse = true;
    server.use(http.post('/execute/ha_service', () => (refuse
      ? HttpResponse.json({ status: 'FAILURE', message: 'Not now' }, { status: 200 })
      : HttpResponse.json({ status: 'SUCCESS' }, { status: 200 }))));
    render(<ToggleControl entity={lamp()} />);
    await userEvent.click(screen.getByRole('switch', { name: 'Toggle Porch Lamp' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Not now');

    refuse = false;
    await userEvent.click(screen.getByRole('switch', { name: 'Toggle Porch Lamp' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'true');
  });

  it('puts a select back to the hub\'s option when the change fails', async () => {
    server.use(http.post('/execute/ha_service', () => HttpResponse.json(
      { status: 'FAILURE', message: 'The Echo did not keep More Sensitive' }, { status: 200 })));
    const entity = lamp({
      entity_id: 'select.echo_wake_word_sensitivity', domain: 'select', name: 'Wake Word Sensitivity',
      state: 'standard', attributes: { options: ['standard', 'more', 'most'] },
    });
    render(<SelectControl entity={entity} />);
    const select = screen.getByRole('combobox', { name: 'Wake Word Sensitivity' });
    await userEvent.selectOptions(select, 'more');
    expect(await screen.findByRole('alert')).toHaveTextContent('did not keep More Sensitive');
    await waitFor(() => expect(screen.getByRole('combobox')).toHaveValue('standard'));
  });

  it('does not silently flip back when a refetch shows the hub did not keep the change', async () => {
    server.use(http.post('/execute/ha_service', () => HttpResponse.json({ status: 'SUCCESS' }, { status: 200 })));
    const onChanged = vi.fn();
    const view = render(<ToggleControl entity={lamp()} onChanged={onChanged} />);
    const toggle = screen.getByRole('switch', { name: 'Toggle Porch Lamp' });
    await userEvent.click(toggle);
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    // A refetch returns the old state (the hub never kept the change).
    view.rerender(<ToggleControl entity={lamp({ state: 'off' })} onChanged={onChanged} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('did not keep the change');
    expect(screen.getByRole('switch', { name: 'Toggle Porch Lamp' })).toHaveAttribute('aria-checked', 'false');
  });
});
