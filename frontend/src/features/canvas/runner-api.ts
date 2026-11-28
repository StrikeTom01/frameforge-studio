import { canvasRequest, type GraphIssue } from './dag-api';
export interface CompileRequest {definition_revision:number;targets?:string[];mode:'real'|'dry_run';video_options?:Record<string,{resolution?:string}>}
export interface CompileResult {valid:boolean;structural_valid:boolean;errors:GraphIssue[];target_closure:string[];topological_order:string[];input_digest:string|null}
export interface PortValue {type:string;digest:string;value:Record<string,unknown>}
export interface NodeExecution {node_id:string;type:string;status:string;input_digest:string|null;outputs:Record<string,PortValue>;task_id:string|null;reason_code:string|null;message:string|null;reused_from:{run_id:string;node_id:string}|null}
export interface RunSummary {id:string;project_id:string;definition_revision:number;snapshot_id:string;status:string;mode:'real'|'dry_run';targets:string[];created_at:string;updated_at:string}
export interface RunDetail extends RunSummary {snapshot_digest:string;target_closure:string[];nodes:NodeExecution[];errors:GraphIssue[];can_pause:boolean;can_resume:boolean;can_rerun:boolean}
export interface NodeDetail extends NodeExecution {inputs:Record<string,PortValue[]>;quote_parameters:Record<string,unknown>|null;review_action:string|null}
export const runnerApi={
 compile:(p:string,body:CompileRequest)=>canvasRequest<CompileResult>(p,'custom/compile',body),
 list:(p:string)=>canvasRequest<{runs:RunSummary[];next_cursor:string|null}>(p,'custom/runs'),
 run:(p:string,id:string)=>canvasRequest<RunDetail>(p,`custom/runs/${id}`),
 node:(p:string,r:string,n:string)=>canvasRequest<NodeDetail>(p,`custom/runs/${r}/nodes/${n}`),
 byCommand:(p:string,id:string)=>canvasRequest<RunDetail>(p,`custom/requests/${id}`),
 command:(p:string,path:string,body:Record<string,unknown>)=>canvasRequest<RunDetail>(p,`custom/${path}`,body),
 compare:(p:string,a:string,b:string)=>canvasRequest<{nodes:Array<{node_id:string;change:string;input_changed:boolean;output_changed:boolean}>}>(p,`custom/runs/${a}/compare/${b}`),
};
