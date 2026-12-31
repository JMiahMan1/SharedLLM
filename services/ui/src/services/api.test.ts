import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api, apiClient } from './api';
import { AxiosResponse } from 'axios';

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
        post: vi.fn(),
        get: vi.fn(),
        patch: vi.fn(),
        delete: vi.fn(),
      })),
    },
  };
});

describe('api service', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('the private chat reads, sends, deletes and marks read through its own routes, never Talk', async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ data: { status: 'SUCCESS', detail: { messages: [] } } } as AxiosResponse);
    vi.mocked(apiClient.post).mockResolvedValue({ data: { status: 'SUCCESS' } } as AxiosResponse);
    vi.mocked(apiClient.delete).mockResolvedValue({ data: { status: 'SUCCESS' } } as AxiosResponse);

    await api.getPrivateMessages('abc123', 80);
    expect(apiClient.get).toHaveBeenCalledWith('/api/private-chat/chats/abc123/messages', { params: { limit: 80 } });
    await api.waitPrivateMessages('abc123', 151, 25);
    expect(vi.mocked(apiClient.get).mock.calls[1][0]).toBe('/api/private-chat/chats/abc123/messages/wait');
    expect(vi.mocked(apiClient.get).mock.calls[1][1]).toMatchObject({ params: { last_id: 151, wait: 25 }, timeout: 45_000 });
    await api.sendPrivateMessage('abc123', 'sealed', 104);
    expect(apiClient.post).toHaveBeenCalledWith('/api/private-chat/chats/abc123/messages', { sealed: 'sealed', reply_to: 104 });
    await api.sendPrivateMessage('abc123', 'sealed');
    expect(apiClient.post).toHaveBeenLastCalledWith('/api/private-chat/chats/abc123/messages', { sealed: 'sealed' });
    await api.deletePrivateMessage('abc123', 104);
    expect(apiClient.delete).toHaveBeenCalledWith('/api/private-chat/chats/abc123/messages/104');
    await api.markPrivateChatRead('abc123');
    expect(apiClient.post).toHaveBeenLastCalledWith('/api/private-chat/chats/abc123/read', {});
    const urls = [...vi.mocked(apiClient.get).mock.calls, ...vi.mocked(apiClient.post).mock.calls].map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('/talk/'))).toBe(false);
  });

  it('login should call /api/auth/login', async () => {
    const mockData = { api_key: 'test-token', username: 'testuser', is_admin: true };
    vi.mocked(apiClient.post).mockResolvedValue({ data: mockData } as AxiosResponse);

    const result = await api.login('testuser', 'password');
    expect(apiClient.post).toHaveBeenCalledWith('/api/auth/login', { username: 'testuser', password: 'password' });
    expect(result).toEqual(mockData);
  });

  it('getMe should call /api/users/me', async () => {
    const mockProfile = { id: '1', username: 'testuser', display_name: 'Test User', is_admin: true };
    vi.mocked(apiClient.get).mockResolvedValue({ data: mockProfile } as AxiosResponse);

    const result = await api.getMe();
    expect(apiClient.get).toHaveBeenCalledWith('/api/users/me');
    expect(result.full_name).toEqual('Test User');
    expect(result.role).toEqual('admin');
  });

  it('getWorkspaces should normalize object responses from the backend', async () => {
    const mockWorkspaces = [{ id: 'ws1', display_name: 'SharedLLM', local_path: 'SharedLLM', sync_mode: 'local_git_authoritative', scope: 'user', capabilities: [], auto_pull_enabled: false }];
    vi.mocked(apiClient.get).mockResolvedValue({ data: { status: 'SUCCESS', workspaces: mockWorkspaces } } as AxiosResponse);

    const result = await api.getWorkspaces();
    expect(apiClient.get).toHaveBeenCalledWith('/api/workspaces');
    expect(result).toEqual(mockWorkspaces);
  });

  it('getWorkspaces should preserve legacy array responses', async () => {
    const mockWorkspaces = [{ id: 'ws1', display_name: 'SharedLLM', local_path: 'SharedLLM', sync_mode: 'local_git_authoritative', scope: 'user', capabilities: [], auto_pull_enabled: false }];
    vi.mocked(apiClient.get).mockResolvedValue({ data: mockWorkspaces } as AxiosResponse);

    const result = await api.getWorkspaces();
    expect(result).toEqual(mockWorkspaces);
  });

  it('globalSearch should call /api/search', async () => {
    const mockResults = { answer: 'test answer', files: [] };
    vi.mocked(apiClient.get).mockResolvedValue({ data: mockResults } as AxiosResponse);

    const result = await api.globalSearch('test query');
    expect(apiClient.get).toHaveBeenCalledWith('/api/search?q=test%20query');
    expect(result).toEqual(mockResults);
  });

  it('globalSearch should forward an abort signal so stale searches can be cancelled', async () => {
    const mockResults = { answer: 'test answer', files: [] };
    vi.mocked(apiClient.get).mockResolvedValue({ data: mockResults } as AxiosResponse);
    const controller = new AbortController();

    const result = await api.globalSearch('slow query', controller.signal);

    expect(apiClient.get).toHaveBeenCalledWith('/api/search?q=slow%20query', { signal: controller.signal });
    expect(result).toEqual(mockResults);
  });

  it('createTimer should call the communication timer endpoint', async () => {
    const mockResult = { status: 'SUCCESS', message: 'Set timer', service: 'timer_add' };
    vi.mocked(apiClient.post).mockResolvedValue({ data: mockResult } as AxiosResponse);

    const result = await api.createTimer({ title: 'Kitchen Timer', duration_str: '10m' });
    expect(apiClient.post).toHaveBeenCalledWith('/api/communication/timers', { title: 'Kitchen Timer', duration_str: '10m' });
    expect(result).toEqual(mockResult);
  });

  it('getTalkMessages should call the talk message endpoint', async () => {
    const mockResult = { status: 'SUCCESS', message: 'Loaded 1 message(s).', service: 'talk_messages' };
    vi.mocked(apiClient.get).mockResolvedValue({ data: mockResult } as AxiosResponse);

    const result = await api.getTalkMessages('room-alpha', 25);
    expect(apiClient.get).toHaveBeenCalledWith('/api/communication/talk/messages?token=room-alpha&limit=25');
    expect(result).toEqual(mockResult);
  });

  it('sendTalkVoice should call the talk voice endpoint', async () => {
    const mockResult = { status: 'SUCCESS', message: 'Voice message sent.', service: 'talk_send_voice' };
    vi.mocked(apiClient.post).mockResolvedValue({ data: mockResult } as AxiosResponse);

    const result = await api.sendTalkVoice({
      token: 'room-alpha',
      audio_base64: 'data:audio/webm;base64,AAAA',
      mime_type: 'audio/webm',
      file_name: 'voice.webm',
      caption: 'Update',
    });
    expect(apiClient.post).toHaveBeenCalledWith('/api/communication/talk/voice', {
      token: 'room-alpha',
      audio_base64: 'data:audio/webm;base64,AAAA',
      mime_type: 'audio/webm',
      file_name: 'voice.webm',
      caption: 'Update',
    });
    expect(result).toEqual(mockResult);
  });

  it('getNearbyPlaces should send the right params and include fuel only with diesel', async () => {
    const mockResult = { available: true, places: [] };
    vi.mocked(apiClient.get).mockResolvedValue({ data: mockResult } as AxiosResponse);

    await api.getNearbyPlaces({ lat: 39.7392, lon: -104.9903 }, ['food', 'park'], { radiusM: 3000, limit: 20 });
    expect(apiClient.get).toHaveBeenCalledWith('/api/geo/places/nearby', {
      params: {
        near: '39.73920,-104.99030',
        kinds: 'food,park',
        radius_m: 3000,
        limit: 20,
      },
      signal: undefined,
    });

    await api.getNearbyPlaces({ lat: 39.7392, lon: -104.9903 }, ['fuel'], { diesel: true });
    expect(apiClient.get).toHaveBeenLastCalledWith('/api/geo/places/nearby', {
      params: {
        near: '39.73920,-104.99030',
        kinds: 'fuel',
        fuel: 'diesel',
      },
      signal: undefined,
    });
  });

  it('getMeetup should send kinds only when given', async () => {
    const mockResult = { mode: 'driving', people: ['a', 'b'], skipped: [], places: [] };
    vi.mocked(apiClient.get).mockResolvedValue({ data: mockResult } as AxiosResponse);

    await api.getMeetup('a,b', 'driving');
    expect(apiClient.get).toHaveBeenCalledWith('/api/geo/meetup', {
      params: { people: 'a,b', mode: 'driving' },
      signal: undefined,
    });

    await api.getMeetup('a,b', 'driving', undefined, undefined, ['food', 'park']);
    expect(apiClient.get).toHaveBeenLastCalledWith('/api/geo/meetup', {
      params: { people: 'a,b', mode: 'driving', kinds: 'food,park' },
      signal: undefined,
    });
  });

  it('getChatLinkPreview should call the family chat link preview endpoint', async () => {
    const mockPreview = { url: 'https://example.com/', title: 'Example', kind: 'link' };
    vi.mocked(apiClient.post).mockResolvedValue({ data: { preview: mockPreview } } as AxiosResponse);

    const result = await api.getChatLinkPreview('room-abc', 'https://example.com/');
    expect(apiClient.post).toHaveBeenCalledWith('/api/chat/rooms/room-abc/link-preview', { url: 'https://example.com/' }, { signal: undefined, timeout: 20_000 });
    expect(result).toEqual(mockPreview);
  });

  it('getChatLinkPreview should forward an abort signal', async () => {
    const mockPreview = { url: 'https://example.com/', title: 'Example', kind: 'link' };
    vi.mocked(apiClient.post).mockResolvedValue({ data: { preview: mockPreview } } as AxiosResponse);
    const controller = new AbortController();

    const result = await api.getChatLinkPreview('room-abc', 'https://example.com/', controller.signal);
    expect(apiClient.post).toHaveBeenCalledWith('/api/chat/rooms/room-abc/link-preview', { url: 'https://example.com/' }, { signal: controller.signal, timeout: 20_000 });
    expect(result).toEqual(mockPreview);
  });
});
