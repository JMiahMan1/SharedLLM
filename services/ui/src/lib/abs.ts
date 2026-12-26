import { apiClient } from '../services/api';

/**
 * The household's Audiobookshelf connection, through the gateway's
 * /api/media/audiobookshelf/admin/connection routes
 * (services/gateway/abs_accounts.py over services/identity/abs_setup.py).
 */

export interface AbsConnection {
  configured: boolean;
  url: string;
  auth: 'api_key';
  admin_user: string;
  has_secret: boolean;
}

export interface AbsConnectionInput {
  url: string;
  auth: 'api_key';
  admin_user: string;
  secret: string;
}

export interface AbsCheck {
  ok: boolean;
  version?: string;
  message?: string;
  hint?: string;
}

export interface AbsStatus {
  configured: boolean;
  ok: boolean;
  version?: string | null;
  message?: string;
  url?: string;
}

/** Real sign-ins to a real server take longer than an ordinary call. */
const SLOW = { timeout: 40_000 };

export async function getAbsConnection(): Promise<AbsConnection> {
  return (await apiClient.get('/api/media/audiobookshelf/admin/connection')).data;
}

export async function getAbsConnectionStatus(): Promise<AbsStatus> {
  return (await apiClient.get('/api/media/audiobookshelf/admin/connection/status', SLOW)).data;
}

export async function testAbsConnection(payload: AbsConnectionInput): Promise<AbsCheck> {
  return (await apiClient.post('/api/media/audiobookshelf/admin/connection/test', payload, SLOW)).data;
}

export async function saveAbsConnection(payload: AbsConnectionInput): Promise<AbsConnection> {
  return (await apiClient.put('/api/media/audiobookshelf/admin/connection', payload, SLOW)).data;
}

export async function removeAbsConnection(): Promise<AbsConnection> {
  return (await apiClient.delete('/api/media/audiobookshelf/admin/connection')).data;
}

/** What an error from any of the calls above may safely say to the reader. */
export function absErrorText(error: unknown, fallback = 'Could not reach Audiobookshelf'): string {
  const err = error as { response?: { data?: { detail?: string; hint?: string } }; message?: string } | null;
  const detail = err?.response?.data?.detail;
  if (detail) return detail;
  if (err?.message) return err.message;
  return fallback;
}
