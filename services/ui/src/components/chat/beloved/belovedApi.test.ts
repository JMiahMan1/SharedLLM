import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AxiosResponse } from 'axios';
import { api, apiClient } from '../../../services/api';

vi.mock('axios', async () => {
  const actual = await vi.importActual('axios');
  return {
    ...actual,
    default: {
      create: vi.fn(() => ({
        interceptors: {
          request: { use: vi.fn(), eject: vi.fn() },
          response: { use: vi.fn(), eject: vi.fn() },
        },
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        patch: vi.fn(),
        delete: vi.fn(),
      })),
    },
  };
});

const reply = (data: unknown) => ({ data } as AxiosResponse);

describe('Beloved metadata API calls', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('posts only a kind to /seen and fetches activity metadata', async () => {
    vi.mocked(apiClient.post).mockResolvedValue(reply({ shared: true, notified: false }));
    vi.mocked(apiClient.get).mockResolvedValue(reply({ me: 'partnerA', activity: [{ who: 'partnerB', what: 'note', at: 10 }] }));

    await expect(api.belovedSeen('room one', 'page')).resolves.toEqual({ shared: true, notified: false });
    expect(apiClient.post).toHaveBeenCalledWith('/api/private-chat/chats/room%20one/beloved/seen', { what: 'page' });
    for (const what of ['gallery', 'note', 'prayer', 'idea'] as const) {
      await api.belovedSeen('room one', what);
      const body = vi.mocked(apiClient.post).mock.calls.at(-1)?.[1];
      expect(body).toEqual({ what });
      expect(JSON.stringify(body)).not.toContain('sealed');
    }

    const activity = await api.belovedActivity('room one');
    expect(apiClient.get).toHaveBeenCalledWith('/api/private-chat/chats/room%20one/beloved/activity');
    expect(activity.activity[0]).toEqual({ who: 'partnerB', what: 'note', at: 10 });
  });

  it('reads and writes preferences without any sealed content', async () => {
    const prefs = { share_activity: false, encouragements: true, encourage_hour: 8, devotion_reminders: true, devotion_hour: 8, feature_reminders: true };
    vi.mocked(apiClient.get).mockResolvedValue(reply(prefs));
    vi.mocked(apiClient.put).mockResolvedValue(reply(prefs));

    await expect(api.getBelovedPrefs('tok')).resolves.toEqual(prefs);
    expect(apiClient.get).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/prefs');
    await expect(api.setBelovedPrefs('tok', { encourage_hour: 8 })).resolves.toEqual(prefs);
    expect(apiClient.put).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/prefs', { encourage_hour: 8 });
    expect(JSON.stringify(vi.mocked(apiClient.put).mock.calls[0][1])).not.toContain('sealed');
  });

  it('sends a test notification without sealed content', async () => {
    vi.mocked(apiClient.post).mockResolvedValue(reply({ delivered: true }));
    await expect(api.belovedTestNotice('tok')).resolves.toEqual({ delivered: true });
    expect(apiClient.post).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/test-notice');
  });

  it('searches Calibre books, saves study sources, and reads or makes today\'s study', async () => {
    vi.mocked(apiClient.get).mockResolvedValue(reply({ available: true, books: [] }));
    await api.getBelovedCalibreBooks('tok', 'marriage');
    expect(apiClient.get).toHaveBeenLastCalledWith('/api/private-chat/chats/tok/beloved/calibre-books', { params: { q: 'marriage' } });
    await api.getBelovedCalibreBooks('tok');
    expect(apiClient.get).toHaveBeenLastCalledWith('/api/private-chat/chats/tok/beloved/calibre-books', { params: undefined });

    const sources = { enabled: true, books: [{ id: 7, title: 'The Meaning of Marriage', authors: 'Timothy Keller' }], chapter_index: 0, updated_at: 1 };
    vi.mocked(apiClient.get).mockResolvedValue(reply(sources));
    vi.mocked(apiClient.put).mockResolvedValue(reply(sources));
    await expect(api.getBelovedStudySources('tok')).resolves.toEqual(sources);
    expect(apiClient.get).toHaveBeenLastCalledWith('/api/private-chat/chats/tok/beloved/study-sources');
    await api.updateBelovedStudySources('tok', { enabled: true, books: sources.books });
    expect(apiClient.put).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/study-sources', { enabled: true, books: sources.books });

    vi.mocked(apiClient.get).mockResolvedValue(reply({ study: null, enabled: true, books_count: 1 }));
    await api.getBelovedTodayStudy('tok', '2026-01-15');
    expect(apiClient.get).toHaveBeenLastCalledWith('/api/private-chat/chats/tok/beloved/study/today', { params: { day: '2026-01-15' } });

    const study = { day: '2026-01-15', title: 'A Covenant of Grace' };
    vi.mocked(apiClient.post).mockResolvedValue(reply({ study }));
    await expect(api.generateBelovedTodayStudy('tok', { day: '2026-01-15', advance: true })).resolves.toEqual({ study });
    expect(apiClient.post).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/study/generate', { day: '2026-01-15', advance: true }, { timeout: 320_000 });
  });

  it('sends notify on record updates and defaults it to false', async () => {
    vi.mocked(apiClient.put).mockResolvedValue(reply({ id: 'abc', notified: true }));

    const updated = await api.updateBelovedRecord('tok', 'note', 'abc', 'sealed-text', true);
    expect(apiClient.put).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/note/abc', { sealed: 'sealed-text', notify: true });
    expect(updated.notified).toBe(true);

    await api.updateBelovedRecord('tok', 'note', 'abc', 'sealed-text');
    expect(apiClient.put).toHaveBeenLastCalledWith('/api/private-chat/chats/tok/beloved/note/abc', { sealed: 'sealed-text', notify: false });

    await api.replaceBelovedRecord('tok', 'note', 'abc', 'sealed-text');
    expect(apiClient.put).toHaveBeenLastCalledWith('/api/private-chat/chats/tok/beloved/note/abc', { sealed: 'sealed-text', notify: false });
  });

  it('fetches, adds, updates, and deletes milestones', async () => {
    const milestones = {
      me: 'partnerA',
      milestones: [
        { id: 'ms1', title: '10th Anniversary', date: '2026-06-15', type: 'anniversary', years: 10, description: 'A decade together', created_at: 1_000_000_000, celebrated: false, is_past: false, is_today: false, days_until: 30 },
        { id: 'ms2', title: 'First Date', date: '2016-03-20', type: 'first_date', years: null, description: '', created_at: 1_000_000_001, celebrated: true, is_past: true, is_today: false, days_until: -100 },
      ],
      updated_at: 1_000_000_002,
    };
    vi.mocked(apiClient.get).mockResolvedValue(reply(milestones));
    await expect(api.getBelovedMilestones('tok')).resolves.toEqual(milestones);
    expect(apiClient.get).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/milestones');

    const newMs = { id: 'ms3', title: 'Wedding', date: '2026-08-01', type: 'wedding' as const, years: 1, description: 'Our big day', created_at: 2_000_000_000, celebrated: false };
    vi.mocked(apiClient.post).mockResolvedValue(reply(newMs));
    await expect(api.addBelovedMilestone('tok', { title: 'Wedding', date: '2026-08-01', type: 'wedding', years: 1, description: 'Our big day' })).resolves.toEqual(newMs);
    expect(apiClient.post).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/milestones', { title: 'Wedding', date: '2026-08-01', type: 'wedding', years: 1, description: 'Our big day' });

    const updatedMs = { ...newMs, title: 'Wedding Anniversary', celebrated: true };
    vi.mocked(apiClient.put).mockResolvedValue(reply(updatedMs));
    await expect(api.updateBelovedMilestone('tok', 'ms3', { title: 'Wedding Anniversary', celebrated: true })).resolves.toEqual(updatedMs);
    expect(apiClient.put).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/milestones/ms3', { title: 'Wedding Anniversary', celebrated: true });

    vi.mocked(apiClient.delete).mockResolvedValue(reply(undefined));
    await api.deleteBelovedMilestone('tok', 'ms3');
    expect(apiClient.delete).toHaveBeenCalledWith('/api/private-chat/chats/tok/beloved/milestones/ms3');
  });
});
