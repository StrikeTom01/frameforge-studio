import { create } from 'zustand';
import { api } from '../api/client';
import type { NodePosition, Project, ProjectSummary, StudioTab, View, WorkflowRun, GenerationSettings } from '../types';

let initialization: Promise<void> | undefined;
let projectOpenSequence = 0;

const positionKey = (projectId: string) => `frameforge:positions:${projectId}`;

function loadPositions(projectId: string): Record<string, NodePosition> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(positionKey(projectId)) ?? '{}');
    if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
    return Object.fromEntries(Object.entries(value).filter(([, p]) => p && typeof p === 'object' && Number.isFinite(p.x) && Number.isFinite(p.y)));
  }
  catch { return {}; }
}

export type ModalState =
  | { kind: 'project'; mode: 'new' | 'edit'; idea?: string; genre?: string; importedScript?: string; importedFilename?: string; pendingFiles?: File[]; scriptFile?: File; settings?: GenerationSettings; ratio?: string }
  | { kind: 'shot'; shotId?: string }
  | null;

interface StudioState {
  view: View;
  tab: StudioTab;
  projects: ProjectSummary[];
  project: Project | null;
  selectedNode: string;
  productionShotId: string;
  selectProductionShot: (id: string) => void;
  canvasMode: 'fixed' | 'custom';
  setCanvasMode: (mode: 'fixed' | 'custom') => void;
  draftScript: string | null;
  positions: Record<string, NodePosition>;
  error: string;
  toast: string;
  modal: ModalState;
  loading: boolean;
  run: WorkflowRun | null;
  navigationGuard: string;
  setNavigationGuard: (message: string) => void;
  initialize: () => Promise<void>;
  loadProjects: () => Promise<void>;
  openProject: (id: string, tab?: StudioTab) => Promise<void>;
  syncProject: (project: Project) => Promise<void>;
  setView: (view: View) => void;
  setTab: (tab: StudioTab) => void;
  setSelectedNode: (node: string) => void;
  setDraftScript: (script: string | null) => void;
  savePositions: (positions: Record<string, NodePosition>) => void;
  setError: (error: string) => void;
  setToast: (toast: string) => void;
  setModal: (modal: ModalState) => void;
  setRun: (run: WorkflowRun | null) => void;
}

export const useStudioStore = create<StudioState>((set, get) => ({
  view: 'home', tab: 'canvas', projects: [], project: null, selectedNode: 'script',
  productionShotId: '', selectProductionShot: (id) => { if(get().navigationGuard) set({error:get().navigationGuard}); else set({productionShotId:id,tab:'video'}); },
  draftScript: null, positions: {}, error: '', toast: '', modal: null, run: null, loading: true,
  navigationGuard: '', setNavigationGuard: (navigationGuard) => {
    if (navigationGuard) ++projectOpenSequence;
    set({ navigationGuard });
  },
  canvasMode: 'fixed', setCanvasMode: (canvasMode) => { if(get().navigationGuard) set({error:get().navigationGuard}); else set({canvasMode}); },
  initialize: () => initialization ??= (async () => {
    let savedSession: string | null = null;
    try { savedSession = localStorage.getItem('frameforge:session'); } catch { /* Continue when storage is unavailable. */ }
    await get().loadProjects();
    try {
      const session = JSON.parse(savedSession ?? '{}');
      if (session.projectId && get().projects.some(p => p.id === session.projectId)) await get().openProject(session.projectId, ['canvas', 'script', 'design', 'storyboard', 'video', 'export'].includes(session.tab) ? session.tab : 'canvas');
      if (['home', 'studio', 'library', 'projects', 'tasks', 'capabilities'].includes(session.view)) set({ view: session.view });
    } catch { /* Invalid local preferences never block the workspace. */ }
    // Restore the selected project before mounting Home or an editor. Mounting
    // Home midway lets QuickCreation's recovery guard block openProject.
    set({ loading: false });
  })(),
  loadProjects: async () => {
    // `loading` is the initial boot gate. Background list refresh must not
    // unmount an editor or an in-flight quick creation.
    try { set({ projects: await api.listProjects(), error: '' }); }
    catch (error) { set({ error: error instanceof Error ? error.message : String(error) }); }
  },
  openProject: async (id, tab) => {
    if (get().navigationGuard) { set({ error: get().navigationGuard }); return; }
    const selection = ++projectOpenSequence;
    try {
      const [project, { runs }] = await Promise.all([api.getProject(id), api.listRuns(id)]);
      if (selection !== projectOpenSequence || get().navigationGuard) return;
      const latest = runs[0];
      set({ productionShotId: '', project, run: latest?.input_revision === project.revision ? latest : null, tab: tab ?? (project.status === 'ready_for_generation' ? 'video' : 'script'), view: 'studio', draftScript: null, selectedNode: 'script', positions: loadPositions(id), error: '' });
    } catch (error) { if (selection === projectOpenSequence) set({ error: error instanceof Error ? error.message : String(error) }); }
  },
  syncProject: async (project) => {
    const current = get().project;
    if (current?.id !== project.id || current.revision > project.revision) return;
    set({ project, run: get().run?.input_revision === project.revision ? get().run : null, error: '' });
    try { set({ projects: await api.listProjects() }); }
    catch (error) { set({ error: error instanceof Error ? error.message : String(error) }); }
  },
  setView: (view) => { if (get().navigationGuard && view !== get().view) set({error:get().navigationGuard}); else set({view}); },
  setTab: (tab) => { if (get().navigationGuard && tab !== get().tab) set({error:get().navigationGuard}); else set({tab}); },
  setSelectedNode: (selectedNode) => set({ selectedNode }),
  setDraftScript: (draftScript) => set({ draftScript }),
  savePositions: (positions) => {
    const projectId = get().project?.id;
    set({ positions });
    try { if (projectId) localStorage.setItem(positionKey(projectId), JSON.stringify(positions)); }
    catch { set({ error: '浏览器存储不可用：当前布局暂未保存，内容和已保存的项目不受影响。' }); }
  },
  setError: (error) => set({ error }), setToast: (toast) => set({ toast }),
  setModal: (modal) => { if (modal && get().navigationGuard) set({error:get().navigationGuard}); else set({modal}); },
  setRun: (run) => {
    const project = get().project;
    if (run && (!project || run.project_id !== project.id || run.input_revision < project.revision)) return;
    set({ run });
  },
}));

useStudioStore.subscribe(state => {
  try { localStorage.setItem('frameforge:session', JSON.stringify({ view: state.view, tab: state.tab, projectId: state.project?.id })); } catch { /* Storage can be disabled. */ }
});
