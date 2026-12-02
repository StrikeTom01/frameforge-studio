import type { Project, ProjectInput, ProjectSummary, ShotInput, WorkflowRun, GenerationSettings, ProviderCapability, AssistDraft, AssistModel, AssistPurpose, CreativeDocument, AssistRequest } from '../types';

const API_BASE = import.meta.env.VITE_API_BASE ?? '/api';

export class HttpError extends Error { constructor(message: string, public httpStatus: number) { super(message); } }

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const detail = Array.isArray(payload.detail)
      ? payload.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join('; ')
      : payload.detail;
    const message = detail || payload.reason || payload.error;
    throw new HttpError(typeof message === 'string' ? message : message ? JSON.stringify(message) : `请求失败 (${response.status})`, response.status);
  }
  return response.status === 204 ? (null as T) : response.json() as Promise<T>;
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

export const api = {
  quickProjectReceipt: (id: string) => request<Project>(`/quick-projects/requests/${encodeURIComponent(id)}`),
  videoOrderReceipt: (id: string, quoteId: string) => request<GenerationTask>(`/projects/${id}/generation-orders/${encodeURIComponent(quoteId)}`),
  generationTask: (id: string, taskId: string) => request<GenerationTask>(`/projects/${id}/generation-tasks/${encodeURIComponent(taskId)}`),
  quickProject: (body: { title?: string; concept: string; aspect_ratio: string; duration_sec: number; confirm_content: true; request_id: string }) => request<Project>('/quick-projects', json(body)),
  assistModels: (refresh = false) => request<{models: AssistModel[]; default_model_id: string; catalog_error?: string}>(`/assist/models${refresh ? '?refresh=true' : ''}`),
  assistDrafts: (projectId: string | undefined, purpose: AssistPurpose) => request<{drafts: AssistDraft[]}>(`/assist/drafts?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), purpose })}`),
  assistDraft: (id: string) => request<AssistDraft>(`/assist/drafts/${encodeURIComponent(id)}`),
  assistByRequest: (id: string) => request<AssistDraft>(`/assist/requests/${encodeURIComponent(id)}`),
  assistCreate: async (body: AssistRequest) => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 60000);
    try { return await request<AssistDraft>('/assist/drafts', { ...json(body), signal: controller.signal }); }
    finally { window.clearTimeout(timer); }
  },
  assistApply: (id: string, revision: number, content?: string) => request<Project>(`/assist/drafts/${encodeURIComponent(id)}/apply`, json({ expected_revision: revision, ...(content === undefined ? {} : { content }) })),
  saveCreativeDocument: (id: string, purpose: 'character' | 'scene', content: string, expected_revision: number) => request<Project>(`/projects/${id}/creative-documents/${purpose}`, { ...json({content, expected_revision}), method: 'PUT' }),
  creativeDocuments: (id: string) => request<{documents: CreativeDocument[]}>(`/projects/${id}/creative-documents`),
  quoteVideo: (id: string, parameters: Record<string, unknown>) => request<VideoQuote>(`/projects/${id}/generation-quote`, json({ parameters })),
  generateRealVideo: (id: string, parameters: Record<string, unknown>, quote: VideoQuote) => request<GenerationTask>(`/projects/${id}/generation-tasks`, json({ kind: 'video', mode: 'real', parameters, quote_id: quote.quote_id, confirm_paid: true, max_cost_rmb: quote.maximum_rmb })),
  capabilities: () => request<{ providers: ProviderCapability[] }>('/providers/capabilities'),
  listRuns: (id: string) => request<{ runs: WorkflowRun[] }>(`/projects/${id}/runs`),
  designs: (id: string) => request<{ characters: Array<{ id: string; name: string; data: Record<string, unknown> }>; scenes: Array<{ id: string; name: string; data: Record<string, unknown> }> }>(`/projects/${id}/characters`).then(async characters => ({ ...characters, ...await request<{ scenes: Array<{ id: string; name: string; data: Record<string, unknown> }> }>(`/projects/${id}/scenes`) })),
  saveSettings: (id: string, settings: GenerationSettings) => request<GenerationSettings>(`/projects/${id}/generation-settings`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(settings) }),
  listProjects: () => request<ProjectSummary[]>('/projects'),
  getProject: (id: string) => request<Project>(`/projects/${id}`),
  createProject: (body: ProjectInput) => request<Project>('/projects', { ...json(body) }),
  updateProject: (id: string, body: Partial<ProjectInput>) => request<Project>(`/projects/${id}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }),
  deleteProject: (id: string) => request<void>(`/projects/${id}`, { method: 'DELETE' }),
  createDemoScript: (id: string) => request<Project>(`/projects/${id}/script/demo`, json({})),
  saveScript: (id: string, script: string) => request<Project>(`/projects/${id}/script`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ script }),
  }),
  importScript: (id: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<Project>(`/projects/${id}/script/import`, { method: 'POST', body: form });
  },
  approveScript: (id: string) => request<Project>(`/projects/${id}/script/approve`, json({})),
  approveStoryboard: (id: string) => request<Project>(`/projects/${id}/storyboard/approve`, json({})),
  createShot: (id: string, body: ShotInput) => request<Project>(`/projects/${id}/shots`, { ...json(body) }),
  updateShot: (projectId: string, shotId: string, body: Partial<ShotInput>) => request<Project>(`/projects/${projectId}/shots/${shotId}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }),
  deleteShot: (projectId: string, shotId: string) => request<Project>(`/projects/${projectId}/shots/${shotId}`, { method: 'DELETE' }),
  addNote: (id: string, text: string) => request<Project>(`/projects/${id}/notes`, json({ text })),
  uploadAsset: (id: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<Project>(`/projects/${id}/assets`, { method: 'POST', body: form });
  },
  createRun: (id: string, mode: 'mock' | 'llm' = 'mock') => request<WorkflowRun>(`/projects/${id}/runs`, { ...json({ mode }) }),
  getRun: (projectId: string, runId: string) => request<WorkflowRun>(`/projects/${projectId}/runs/${runId}`),
  resumeRun: (projectId: string, runId: string) => request<WorkflowRun>(`/projects/${projectId}/runs/${runId}/resume`, json({})),
  approveRun: (projectId: string, run: WorkflowRun, decision: 'approved' | 'rejected') => {
    const pending = run.state.pending_approval;
    if (!pending) throw new Error('当前运行没有等待审批的版本');
    return request<{ approval: unknown; run: WorkflowRun }>(`/projects/${projectId}/approvals`, { ...json({ run_id: run.id, target_type: pending.target_type, target_version_id: pending.target_version_id, decision }) });
  },
  createGenerationTask: (projectId: string, parameters: Record<string, unknown> = {}, mode: 'dry_run' | 'real' = 'dry_run', estimatedCostUsd = 0) => request<GenerationTask>(`/projects/${projectId}/generation-tasks`, {
    ...json({ kind: 'video', mode, estimated_cost_usd: estimatedCostUsd, parameters }),
  }),
  listGenerationTasks: (projectId: string) => request<{ tasks: GenerationTask[] }>(`/projects/${projectId}/generation-tasks`),
  refreshGenerationTask: (projectId: string, taskId: string) => request<GenerationTask>(`/projects/${projectId}/generation-tasks/${taskId}/refresh`, json({})),
  retryGenerationTask: (projectId: string, taskId: string) => request<GenerationTask>(`/projects/${projectId}/generation-tasks/${taskId}/retry`, json({})),
};

export interface VideoQuote { quote_id: string; estimated_rmb: number; maximum_rmb: number; currency: string; expires_in_seconds: number }

export interface GenerationTask {
  submission_phase?: string;
  can_retry?: boolean;
  parameters?: Record<string, unknown>;
  created_at?: string;
  id: string;
  project_id?: string;
  kind?: string;
  mode?: 'dry_run' | 'real';
  status: string;
  provider: string;
  attempt: number;
  provider_job_id?: string | null;
  result: { artifact_url?: string; artifact_filename?: string; poster_url?: string; media_type?: string; duration_sec?: number; label?: string; outputs?:Array<{id:string;state:string;preview_url:string|null;width:number|null;height:number|null}> };
  message?: string;
  errors: Array<{ code: string; message: string }>;
}
