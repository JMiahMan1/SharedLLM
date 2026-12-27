import { apiClient } from '../../services/api';

export interface WritingVoice {
  enabled: boolean;
  description: string;
}

export interface WritingVoiceDraft {
  ok: boolean;
  draft: string;
  samples_used: number;
}

export async function getWritingVoice(): Promise<WritingVoice> {
  return (await apiClient.get('/api/writing/voice')).data;
}

export async function saveWritingVoice(voice: WritingVoice): Promise<WritingVoice> {
  return (await apiClient.put('/api/writing/voice', {
    enabled: voice.enabled,
    description: voice.description,
  })).data;
}

export async function deleteWritingVoice(): Promise<void> {
  await apiClient.delete('/api/writing/voice');
}

export async function learnWritingVoice(): Promise<WritingVoiceDraft> {
  return (await apiClient.post('/api/writing/voice/learn')).data;
}

export interface LearnFromDocuments {
  workspace_id: string;
  file_paths: string[];
}

export async function learnWritingVoiceFromDocuments(payload: LearnFromDocuments): Promise<WritingVoiceDraft> {
  return (await apiClient.post('/api/writing/voice/learn-documents', payload)).data;
}

export function writingVoiceError(error: unknown, fallback = 'Could not reach writing voice settings'): string {
  const err = error as { response?: { data?: { detail?: string } }; message?: string } | null;
  const detail = err?.response?.data?.detail;
  if (detail) return detail;
  if (err?.message) return err.message;
  return fallback;
}
