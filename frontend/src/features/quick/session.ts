import type { GenerationTask, VideoQuote } from '../../api/client';

export const QUICK_SESSION_KEY = 'frameforge:quick:v1';
export type QuickPhase = 'preparing' | 'uploading' | 'prepared' | 'quoted' | 'submitting' | 'task';
export interface QuickSession {
  version: 1; requestId: string; concept: string; duration: number; resolution: string; ratio: string;
  mode: string; phase: QuickPhase; projectId?: string; shotId?: string;
  references: Array<{ id: string; filename: string; media_type: string; url: string }>;
  expectedFiles: number; parameters?: Record<string, unknown>;
  quote?: VideoQuote; expiresAt?: number; taskId?: string;
}
export function readQuickSession(): QuickSession | null {
  try {
    const s = JSON.parse(localStorage.getItem(QUICK_SESSION_KEY) || 'null');
    if (s?.version !== 1 || typeof s.requestId !== 'string' || typeof s.concept !== 'string'
      || !['preparing','uploading','prepared','quoted','submitting','task'].includes(s.phase)
      || typeof s.resolution !== 'string' || typeof s.ratio !== 'string' || typeof s.mode !== 'string'
      || !Number.isInteger(s.duration) || s.duration < 4 || s.duration > 15
      || !Number.isInteger(s.expectedFiles) || s.expectedFiles < 0 || s.expectedFiles > 15
      || !Array.isArray(s.references) || s.references.some((r: Record<string,unknown>) => !r ||
        !['id','filename','media_type','url'].every(k=>typeof r[k] === 'string'))
      || (s.projectId !== undefined && typeof s.projectId !== 'string')
      || (s.taskId !== undefined && typeof s.taskId !== 'string')) return null;
    if (s.quote && (typeof s.quote.quote_id !== 'string' || !Number.isFinite(s.quote.estimated_rmb)
      || !Number.isFinite(s.quote.maximum_rmb) || !Number.isFinite(s.expiresAt))) return null;
    return s;
  } catch { return null; }
}
export function saveQuickSession(session: QuickSession | null) {
  // A paid intent cannot proceed unless its recovery receipt is durable locally.
  if (session) localStorage.setItem(QUICK_SESSION_KEY, JSON.stringify(session));
  else localStorage.removeItem(QUICK_SESSION_KEY);
}
export function referenceMode(mode: string, files: Array<{type: string}>): string {
  return mode === 'auto' ? (files.length ? 'reference' : 'text-to-video') : mode;
}
export function referenceError(mode: string, files: Array<{type: string; size: number}>): string | null {
  if (files.some(f => f.size > 15 * 1024 * 1024)) return '单个素材不能超过15 MB';
  const image = files.filter(f => ['image/png','image/jpeg','image/webp'].includes(f.type)).length;
  const video = files.filter(f => f.type === 'video/mp4').length;
  const audio = files.filter(f => ['audio/mpeg','audio/wav','audio/x-wav'].includes(f.type)).length;
  if (image + video + audio !== files.length) return '仅支持 PNG、JPG、WebP、MP4、MP3 和 WAV';
  const resolved = referenceMode(mode, files);
  if (resolved === 'text-to-video' && files.length) return '文生视频不使用参考素材，请切换自动或参考生成';
  if (resolved === 'first-frame' && (image !== 1 || files.length !== 1)) return '首帧模式需要且仅需要一张图片';
  if (resolved === 'first-last' && (image !== 2 || files.length !== 2)) return '首尾帧模式需要两张图片，按首帧、尾帧顺序选择';
  if (resolved === 'reference' && !files.length) return '参考生成至少需要一个素材';
  if (image > 9 || video > 3 || audio > 3) return '最多9张图片、3段视频和3段音频';
  return null;
}
export const terminalTask = (task: GenerationTask) => !['queued','submitted','running','pending','processing'].includes(task.status);
/** An uncertain order must retain its receipt even when it is no longer polled. */
export function canStartNewSession(session: QuickSession, task: GenerationTask | null): boolean {
  if (session.phase === 'preparing' || session.phase === 'submitting') return false;
  if (session.phase !== 'task') return true;
  if (!task || task.id !== session.taskId || task.project_id !== session.projectId) return false;
  if (['completed','dry_run','cancelled'].includes(task.status)) return true;
  if (task.status !== 'failed' || task.can_retry) return false;
  // A failed download is not a failed remote order, even after retries are
  // exhausted or credentials change. Require positive terminal/pre-send proof.
  return task.errors?.at(-1)?.code === 'REMOTE_GENERATION_FAILED'
    || task.submission_phase === 'not_started' && !task.provider_job_id;
}
export const taskStatus: Record<string,string> = {
  queued:'排队中', submitted:'已提交', running:'生成中', pending:'排队中', processing:'生成中',
  completed:'已完成', failed:'生成失败', retryable_failed:'需要恢复', needs_review:'需要处理',
  reconciliation_required:'待核对原订单', dry_run:'本地样片（非 AI）',
};
