import { request } from '../../api/client';
import type { GraphDraft, NodeSpec } from './commands';
export interface DagDocument extends GraphDraft {id:string;schema_version:number;definition_revision:number;layout_revision:number;viewport:{x:number;y:number;zoom:number}|null}
export interface GraphIssue {code:string;node_id?:string;port_id?:string;message:string;blocking?:string}
export interface GraphCheck {valid:boolean;structural_valid:boolean;errors:GraphIssue[];topological_order:string[];target_closure:string[]}
export const canvasRequest=<T,>(pid:string,path:string,body?:unknown,method='POST')=>request<T>(`/projects/${pid}/canvases/${path}`,body===undefined?{}:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
export const dagApi={
 registry:(p:string)=>canvasRequest<{types:NodeSpec[];max_nodes:number;max_edges:number}>(p,'registry'),
 read:(p:string)=>canvasRequest<DagDocument>(p,'custom'),
 validate:(p:string,graph:GraphDraft,targets:string[]=[])=>canvasRequest<GraphCheck>(p,'custom/validate',{schema_version:1,...graph,...(targets.length?{targets}:{})}),
 save:(p:string,graph:GraphDraft,revision:number)=>canvasRequest<DagDocument>(p,'custom/definition',{schema_version:1,...graph,expected_revision:revision},'PUT'),
 layout:(p:string,positions:Record<string,{x:number;y:number}>,viewport:DagDocument['viewport'],revision:number)=>canvasRequest<DagDocument>(p,'custom/layout',{positions,viewport,expected_revision:revision},'PATCH'),
};
