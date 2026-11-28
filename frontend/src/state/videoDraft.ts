import type { GenerationTask } from '../api/client';
export interface VideoDraft { prompt: string; duration: number; resolution: string; mode: string; images: string[]; videos: string[]; audios: string[]; selectedShot: string; ratio: string }
const modes = ['text-to-video', 'first-frame', 'first-last', 'reference'];
const ids = (value: unknown) => Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : [];
export function normalizeVideoDraft(raw: Partial<VideoDraft>, concept = '', ratio = '16:9'): VideoDraft {
  return { prompt: typeof raw.prompt === 'string' ? raw.prompt : concept, duration: Number.isInteger(raw.duration) && Number(raw.duration) >= 4 && Number(raw.duration) <= 15 ? Number(raw.duration) : 4,
    resolution: raw.resolution === '2k' ? '2k' : '768p', mode: modes.includes(raw.mode || '') ? raw.mode! : 'text-to-video',
    images: ids(raw.images), videos: ids(raw.videos), audios: ids(raw.audios), selectedShot: typeof raw.selectedShot === 'string' ? raw.selectedShot : '', ratio: ['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'].includes(raw.ratio || '') ? raw.ratio! : ratio };
}
export function loadVideoDraft(projectId: string, concept: string, ratio: string) {
  try { return normalizeVideoDraft(JSON.parse(localStorage.getItem(`frameforge:video-draft:${projectId}`) || '{}') || {}, concept, ratio); } catch { return normalizeVideoDraft({}, concept, ratio); }
}
export function saveVideoDraft(projectId: string, draft: VideoDraft) {
  try { localStorage.setItem(`frameforge:video-draft:${projectId}`, JSON.stringify(normalizeVideoDraft(draft))); return true; } catch { return false; }
}
function taskReferences(parameters: Record<string, unknown>, kind: string): string[] {
  // Explicit ID lists (including an empty list) win; persisted API tasks use plural wire fields.
  if (Array.isArray(parameters[`${kind}_asset_ids`])) return ids(parameters[`${kind}_asset_ids`]);
  const wire = parameters[`${kind}s`] ?? parameters[`${kind}_refs`];
  return ids(wire).flatMap(ref => /^asset:\/\/[^/]+\/[^/]+$/.test(ref) ? [ref.slice(8).split('/')[0]] : []);
}
export function hasUnrestorableReferences(task: GenerationTask): boolean {
  const p = task.parameters || {};
  return ['image','video','audio'].some(kind => !Array.isArray(p[`${kind}_asset_ids`]) && ids(p[`${kind}s`] ?? p[`${kind}_refs`]).some(ref => !/^asset:\/\/[^/]+\/[^/]+$/.test(ref)));
}
export function taskVideoDraft(task: GenerationTask, concept: string, ratio: string): VideoDraft {
  const p = task.parameters || {};
  const refs = (kind: string) => taskReferences(p, kind);
  return normalizeVideoDraft({ prompt: typeof p.prompt === 'string' ? p.prompt : concept, duration: Number(p.duration_sec), resolution: String(p.resolution || '768p'), mode: String(p.mode || 'text-to-video'), images: refs('image'), videos: refs('video'), audios: refs('audio'), ratio: String(p.aspect_ratio || ratio), selectedShot: '' }, concept, ratio);
}

/** Stable version order is creation order, never the order a retry/poll arrives. */
export function sortVideoVersions(tasks: GenerationTask[]): GenerationTask[] {
  return [...tasks].sort((a,b) => {
    const aTime = Date.parse(a.created_at || '') || 0, bTime = Date.parse(b.created_at || '') || 0;
    return bTime - aTime || a.id.localeCompare(b.id);
  });
}
