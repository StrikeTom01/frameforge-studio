import { request } from '../../api/client';

export interface ExportSource {
  asset_id: string; filename: string; kind: 'video' | 'audio'; available: boolean;
  duration?: number; task_ids: string[]; error?: string;
}
export interface ExportClip { asset_id: string; task_id?: string | null; in_sec: number; out_sec: number; volume: number }
export interface ExportDocument { clips: ExportClip[]; music: { asset_id: string; volume: number } | null; aspect_ratio: '16:9' | '9:16' | '1:1' }
export interface ExportVersion extends ExportDocument {
  version: number; created_at: string; source_mode: 'adoption_snapshot' | 'manual_selection'; current_adoption_status: 'not_asserted';
}
export interface AdoptedState { available: boolean; ready: boolean; shot_count: number; blockers: string[] }
export interface ExportJob {
  id: string; version: number; status: 'queued' | 'running' | 'interrupted' | 'failed' | 'succeeded';
  progress: number; attempt: number; error: string | null; can_retry: boolean; download_url: string | null;
}
const root = (p: string) => `/projects/${encodeURIComponent(p)}/exports`;
const post = (body: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
export const exportApi = {
  adopted: (p: string) => request<AdoptedState>(root(p) + '/adopted'),
  fromAdoptions: (p: string, expected: number, aspect: ExportDocument['aspect_ratio']) => request<ExportVersion>(root(p) + '/versions/from-adoptions', post({ expected_version: expected, aspect_ratio: aspect })),
  sources: (p: string) => request<{ sources: ExportSource[] }>(root(p) + '/sources'),
  versions: (p: string) => request<{ head_version: number; versions: ExportVersion[] }>(root(p) + '/versions'),
  save: (p: string, expected: number, document: ExportDocument) => request<ExportVersion>(root(p) + '/versions', post({
    ...document, expected_version: expected,
    // Historical task provenance is kept server-side; saving a new edit selects its fixed asset.
    clips: document.clips.map(({ task_id: _task, ...clip }) => clip),
  })),
  jobs: (p: string) => request<{ jobs: ExportJob[] }>(root(p) + '/jobs'),
  create: (p: string, version: number, requestId: string) => request<ExportJob>(root(p) + '/jobs', post({ version, request_id: requestId })),
  retry: (p: string, job: ExportJob) => request<ExportJob>(root(p) + `/jobs/${encodeURIComponent(job.id)}/retry`, post({ expected_attempt: job.attempt })),
  download: (p: string, job: ExportJob) => `${import.meta.env.VITE_API_BASE ?? '/api'}${root(p)}/jobs/${encodeURIComponent(job.id)}/download`,
};
