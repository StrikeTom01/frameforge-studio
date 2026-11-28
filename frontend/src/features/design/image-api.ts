import { request } from '../../api/client';
import type { VisualKind, VisualVersion } from './api';
export interface ImageTarget {entity_id:string;kind:VisualKind;slot:string;base_version_id:string|null;expected_entity_version:number;variant_key?:string}
export interface ImageReference {purpose:'identity'|'scene'|'style'|'composition';source:{type:'asset';asset_id:string}|{type:'visual_version';entity_id:string;version_id:string;slot:string}}
export interface ImageModel {id:string;name:string;enabled:boolean;unavailable_reason:string|null;capability_revision:string;enabled_modes:string[];maxReferences:number;resolutions:string[];aspectRatios:string[];limits:{prompt_chars:number};provenance:{verification:string}}
export interface ImageInput {model_id:string;capability_revision:string;mode:'text-to-image'|'multi-reference';prompt:string;resolution:string;aspect_ratio:string;count:1;references:ImageReference[];target:ImageTarget}
export interface ImageQuote {quote_id:string;input_digest:string;project_revision:number;expires_at:string;effective_input:ImageInput;references:Array<{asset_id:string;purpose:string;preview_url:string;sha256:string}>;estimated_rmb:number;maximum_rmb:number;required_freeze_rmb:number;reference_transfer_required:boolean}
export interface ImageSubmit {request_id:string;quote_id:string;expected_input_digest:string;confirm_paid:true;confirm_reference_transfer:boolean}
export interface ImageOutput {id:string;state:string;asset_id:string|null;preview_url:string|null;sha256:string|null;width:number|null;height:number|null;adopted_version_ids:string[];error:{code:string;message:string}|null}
export interface ImageTask {id:string;project_id:string;kind:string;status:string;can_retry:boolean;parameters:ImageInput;result:{outputs:ImageOutput[];actual_cost_rmb:number|null};errors:Array<{code:string;message:string}>;created_at:string;client_request_id?:string}
const json=(body:unknown):RequestInit=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
const base=(p:string)=>`/projects/${p}/visual-assets`;
export const imageApi={
 models:()=>request<{models:ImageModel[];default_model_id:string|null;catalog_error?:string}>('/providers/image-models'),
 quote:(p:string,revision:number,input:ImageInput)=>request<ImageQuote>(base(p)+'/image-quotes',json({expected_project_revision:revision,input})),
 submit:(p:string,body:ImageSubmit)=>request<ImageTask>(base(p)+'/image-tasks',json(body)),
 byRequest:(p:string,id:string)=>request<ImageTask>(base(p)+`/image-requests/${encodeURIComponent(id)}`),
 tasks:(p:string)=>request<{tasks:ImageTask[]}>(`/projects/${p}/generation-tasks`),
 task:(p:string,id:string)=>request<ImageTask>(`/projects/${p}/generation-tasks/${id}`),
 refresh:(p:string,id:string)=>request<ImageTask>(`/projects/${p}/generation-tasks/${id}/refresh`,json({})),
 retry:(p:string,id:string)=>request<ImageTask>(`/projects/${p}/generation-tasks/${id}/retry`,json({})),
 adopt:(p:string,id:string,output:string,target:ImageTarget,requestId:string)=>request<VisualVersion>(base(p)+`/image-tasks/${id}/adopt`,json({request_id:requestId,output_id:output,target})),
};
