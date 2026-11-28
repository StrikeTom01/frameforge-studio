import { request } from '../../api/client';
import type { Asset } from '../../types';
export type VisualKind='character'|'scene'|'style';
export interface VisualVersion {id:string;entity_id:string;version:number;description:string;variant_key:string;attributes:Record<string,string>;slots:Record<string,string>;slot_assets:Record<string,{asset_id:string;url:string;filename:string;sha256:string;width:number;height:number}>;approved:boolean;digest:string}
export interface VisualEntity {id:string;kind:VisualKind;name:string;latest_version:number;versions:VisualVersion[]}
export interface VisualCatalog {entities:VisualEntity[];capabilities:{image_generation:{enabled:boolean;reason?:string}}}
export interface VisualReference {entity_id:string;version_id:string;view:string;purpose:'reference'|'first_frame'|'last_frame'}
export interface ShotBinding {id?:string;version?:number;binding_version?:number;digest?:string;character_refs:VisualReference[];scene_ref?:VisualReference|null;style_ref?:VisualReference|null;stale:boolean;stale_reasons?:string[];references?:Array<VisualReference&{asset_id:string;sha256:string}>;image_asset_ids?:string[]}
const root=(p:string)=>`/projects/${p}/visual-assets`;
const json=(body:unknown,method='POST'):RequestInit=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
export const visualApi={
 list:(p:string)=>request<VisualCatalog>(root(p)),
 create:(p:string,kind:VisualKind,name:string)=>request<VisualEntity>(root(p)+'/entities',json({kind,name})),
 save:(p:string,e:string,body:{expected_version:number;description:string;slots:Record<string,string>;variant_key:string;attributes:Record<string,string>})=>request<VisualVersion>(root(p)+`/entities/${e}/versions`,json(body)),
 approve:(p:string,v:VisualVersion,requestId:string)=>request<unknown>(root(p)+`/versions/${v.id}/approve`,json({expected_digest:v.digest,confirm:true,request_id:requestId})),
 binding:(p:string,s:string)=>request<ShotBinding>(`/projects/${p}/shots/${s}/visual-bindings`),
 bind:(p:string,s:string,body:Record<string,unknown>)=>request<ShotBinding>(`/projects/${p}/shots/${s}/visual-bindings`,json(body,'PUT')),
};
