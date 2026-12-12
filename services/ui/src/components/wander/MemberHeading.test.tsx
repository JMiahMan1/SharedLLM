import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import MemberHeading from './MemberHeading';
import { api } from '../../services/api';

vi.mock('../../services/api', async (orig) => {
  const actual = (await orig()) as { api: Record<string, unknown> };
  return { api: { ...actual.api, getHeading: vi.fn() } };
});

const renderIt = (isMoving: boolean) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemberHeading username="gracie" isMoving={isMoving} />
    </QueryClientProvider>,
  );

describe('MemberHeading', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows the heading line for a moving member', async () => {
    vi.mocked(api.getHeading).mockResolvedValue({ heading_to: { name: 'Home', id: 'zone.home' }, eta_s: 720 } as never);
    renderIt(true);
    expect(await screen.findByText('Heading home, about 12 min')).toBeInTheDocument();
    expect(api.getHeading).toHaveBeenCalledWith('gracie');
  });

  it('shows the place name when the heading is to another place', async () => {
    vi.mocked(api.getHeading).mockResolvedValue({ heading_to: { name: 'Work', id: 'zone.work' }, eta_s: 600 } as never);
    renderIt(true);
    expect(await screen.findByText('Heading to Work, about 10 min')).toBeInTheDocument();
  });

  it('shows nothing when the person is not heading anywhere', async () => {
    vi.mocked(api.getHeading).mockResolvedValue({ heading_to: null } as never);
    renderIt(true);
    expect(api.getHeading).toHaveBeenCalled();
    expect(screen.queryByTestId('member-heading')).toBeNull();
  });

  it('does not fetch while the member is not moving', () => {
    renderIt(false);
    expect(api.getHeading).not.toHaveBeenCalled();
  });
});
