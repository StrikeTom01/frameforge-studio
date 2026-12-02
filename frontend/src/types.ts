export type ProjectStatus = 'draft' | 'script_review' | 'design_review' | 'storyboard_review' | 'ready_for_generation';
export type View = 'home' | 'studio' | 'library' | 'projects' | 'tasks' | 'capabilities';
export interface GenerationSettings { duration_sec: number; resolution: '360P' | '480P' | '720P' }
export interface ProviderCapability { name: string; external: boolean; enabled: boolean; output_kinds: string[]; description: string; duration_range?: number[]; resolutions?: string[]; aspect_ratios?: string[]; modes?: string[]; defaults?: { duration_sec: number; resolution: string; aspect_ratio: string; mode: string } }
export type StudioTab = 'canvas' | 'script' | 'design' | 'storyboard' | 'video' | 'export';

export interface EventItem {
  id: string;
  project_id: string;
  kind: string;
  message: string;
  created_at: string;
}

export interface Shot {
  id: string;
  project_id: string;
  sort_order: number;
  title: string;
  description: string;
  prompt: string;
  camera: string;
  duration_sec: number;
  status: string;
  created_at: string;
}

export interface Asset {
  id: string;
  project_id: string;
  filename: string;
  media_type: string;
  url: string;
  size_bytes: number;
  created_at: string;
}

export interface ProjectSummary {
  id: string;
  title: string;
  concept: string;
  genre: string;
  visual_style: string;
  aspect_ratio: string;
  status: ProjectStatus;
  script: string;
  created_at: string;
  updated_at: string;
  revision: number;
  shot_count: number;
}

export interface Project extends ProjectSummary {
  generation_settings: GenerationSettings;
  shots: Shot[];
  assets: Asset[];
  events: EventItem[];
}

export interface WorkflowRun {
  id: string;
  project_id: string;
  thread_id: string;
  input_revision: number;
  mode: 'mock' | 'llm';
  status: string;
  current_node: string;
  state: {
    character_version_ids?: string[];
    scene_version_ids?: string[];
    pending_approval?: { target_type: string; target_version_id: string; source_mode: string } | null;
    completed_nodes?: string[];
    errors?: Array<{ code: string; message: string }>;
  };
  errors: Array<{ code: string; message: string }>;
}

export interface ProjectInput {
  generation_settings?: GenerationSettings;
  title: string;
  concept: string;
  genre?: string;
  visual_style?: string;
  aspect_ratio?: string;
}

export interface ShotInput {
  title: string;
  description?: string;
  prompt?: string;
  camera?: string;
  duration_sec?: number;
}

export interface NodePosition {
  x: number;
  y: number;
}
export type AssistPurpose = 'idea' | 'prompt' | 'script' | 'character' | 'scene' | 'storyboard';
export interface AssistModel { id: string; name: string; enabled: boolean; external: boolean; purposes: AssistPurpose[]; billing: string | Record<string, unknown> }
export interface AssistDraft { id: string; request_id: string; project_id?: string | null; purpose: AssistPurpose; model_id: string; status: 'running' | 'completed' | 'failed' | 'interrupted'; content: string; data: { shots?: ShotInput[] }; error?: string; created_at: string; project_revision: number | null; applied_at?: string | null }
export interface CreativeDocument { purpose: 'character' | 'scene'; content: string; version: number }

export interface AssistRequest { model_id: string; purpose: AssistPurpose; input: string; instruction?: string; project_id?: string; request_id: string; confirm_usage: true }
