import { useEffect, useState } from 'react';
import { Background, Controls, Handle, MiniMap, Position, ReactFlow, useNodesState, type NodeProps, type ReactFlowInstance, type Node, type Edge, type Viewport } from '@xyflow/react';
import { request } from '../../api/client';
import { useStudioStore } from '../../state/store';
import { Icon } from '../../components/Icon';
import { DagWorkspace } from './DagWorkspace';
import './dag.css';

export const nodeLabels: Record<string,string> = {brief:'创意 Brief',script:'剧本编排',art:'角色 / 风格',storyboard:'分镜规划',render:'视频生成'};
const descriptions:Record<string,string>={brief:'作品想法、风格与画幅',script:'编辑、导入或智能生成剧本',art:'人物三视图、场景与风格资产',storyboard:'镜头内容与角色场景引用',render:'逐镜生成与结果预览'};
interface CanvasDocument {id:string;layout_revision:number;definition_revision:number;nodes:Array<{id:string;type:string;position:{x:number;y:number}}>;edges:Edge[];viewport:Viewport|null}
function ProductionNode({data}:NodeProps){
 return <div className="graph-node"><Handle type="target" position={Position.Left} isConnectable={false}/><div className="node-head"><div className="node-icon"><Icon name={String(data.icon)} size={18}/></div><strong className="node-title">{String(data.title)}</strong></div><p className="node-desc">{String(data.description)}</p><div className="node-foot"><span>{String(data.summary)}</span><span>打开 ›</span></div><Handle type="source" position={Position.Right} isConnectable={false}/></div>;
}
const nodeTypes={production:ProductionNode};
export function openNode(id:string){const s=useStudioStore.getState();s.setSelectedNode(id);if(id==='brief')s.setModal({kind:'project',mode:'edit'});else s.setTab(id==='art'?'design':id==='render'?'video':id==='storyboard'?'storyboard':'script');}

export function CanvasWorkspace(){
 const {canvasMode,setCanvasMode}=useStudioStore();
 return <><div className="canvas-mode-tabs" aria-label="画布模式"><button aria-pressed={canvasMode==='fixed'} onClick={()=>setCanvasMode('fixed')}>固定制作流程</button><button aria-pressed={canvasMode==='custom'} onClick={()=>setCanvasMode('custom')}>自定义工作流</button></div>{canvasMode==='custom'?<DagWorkspace/>:<FixedCanvasWorkspace/>}</>;
}
function FixedCanvasWorkspace(){
 const {project,positions,selectedNode,setSelectedNode}=useStudioStore();
 const [doc,setDoc]=useState<CanvasDocument|null>(null),[nodes,setNodes,onNodesChange]=useNodesState<Node>([]);
 const [flow,setFlow]=useState<ReactFlowInstance|null>(null),[dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const id=project!.id;
 useEffect(()=>{let live=true;void request<CanvasDocument>(`/projects/${id}/canvases/default`).then(d=>{if(!live)return;setDoc(d);setNodes(d.nodes.map(n=>({id:n.id,type:'production',position:d.layout_revision===0?(positions[n.id]??n.position):n.position,data:{title:nodeLabels[n.id],description:descriptions[n.id],icon:({brief:'spark',script:'type',art:'image',storyboard:'layout',render:'film'} as Record<string,string>)[n.id],summary:n.id==='script'?(project!.script?'已保存剧本':'等待输入'):n.id==='storyboard'?`${project!.shots.length} 个镜头`:n.id==='render'?'查看实际任务':'编辑内容与版本'}})));}).catch(e=>live&&setError(String(e)));return()=>{live=false;};},[id]);
 useEffect(()=>{if(flow&&doc?.viewport)void flow.setViewport(doc.viewport);},[flow,doc?.id]);
 async function save(){if(!doc||!flow)return;setBusy(true);setError('');try{const result=await request<CanvasDocument>(`/projects/${id}/canvases/default/layout`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:doc.layout_revision,positions:Object.fromEntries(nodes.map(n=>[n.id,n.position])),viewport:flow.getViewport()})});setDoc(result);setDirty(false);}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <div data-testid="canvas-workspace"><div className="workflow-toolbar"><div><strong>制作流程</strong><span className="workflow-muted">选择节点编辑 · 双击打开步骤</span></div><div className="workflow-actions"><span role="status">{dirty?'布局未保存':doc?`布局 V${doc.layout_revision} · 已同步`:'加载中…'}</span><button disabled={!doc||busy} onClick={()=>void save()}>{busy?'正在保存…':'保存布局'}</button></div></div>{error&&<p role="alert" className="task-error">{error}</p>}<div className="canvas-window react-flow-window"><ReactFlow nodes={nodes.map(n=>({...n,selected:n.id===selectedNode}))} edges={doc?.edges??[]} nodeTypes={nodeTypes} onInit={setFlow} onNodesChange={onNodesChange} onNodeDragStop={()=>setDirty(true)} onMoveEnd={event=>{if(event)setDirty(true);}} onNodeClick={(_,node)=>{setSelectedNode(node.id);if(node.id==='art')openNode(node.id);}} onNodeDoubleClick={(_,node)=>openNode(node.id)} nodesDraggable={!busy} nodesConnectable={false} edgesReconnectable={false} deleteKeyCode={null} fitView minZoom={0.2} maxZoom={3}><Background gap={28}/><Controls/><MiniMap pannable zoomable/></ReactFlow></div><p className="flow-hint">当前为固定制作模板。连线表示制作依赖；点击「角色 / 风格」可编辑人物三视图与场景。布局保存到项目，不影响内容审批。</p></div>;
}

export function NodeInspector(){
 const {project,selectedNode,canvasMode}=useStudioStore();if(!project||canvasMode==='custom')return null;
 const id=selectedNode;
 return <aside className="work-card inspector" data-testid="node-inspector"><div className="inspector-head"><div><strong>{nodeLabels[id]??'制作节点'}</strong><span>当前选中的步骤</span></div></div><div className="inspector-scroll"><p>{descriptions[id]}</p><div className="detail-row"><span>项目内容版本</span><strong>{project.revision}</strong></div>{id==='script'&&<p>{project.script?project.script.slice(0,220):'还没有剧本，可手写、导入或选择模型智能生成。'}</p>}{id==='storyboard'&&<p>{project.shots.length} 个镜头；在分镜中绑定角色与场景版本。</p>}{id==='render'&&<p>正式生成前需确认剧本与分镜。在视频创作中查看模型、参考图、参数和实际任务。</p>}<button className="primary-btn" onClick={()=>openNode(id)}>打开{nodeLabels[id]}</button><p className="small-note">内容与分步骤编辑器共用同一份数据。审批与生成结果以服务端记录为准。</p></div></aside>;
}
