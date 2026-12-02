import {request as sharedRequest} from '../../api/client';
export interface ProductionAsset {id:string;url:string;filename:string;media_type:string}
export interface Candidate {task_id:string;shot_version_id:string|null;kind:string;mode:string;status:string;assets:ProductionAsset[];eligible:boolean;invalid_reasons:string[]}
export interface Adoption {id:string;task_id:string;asset_id:string;valid:boolean;invalid_reasons:string[];asset:ProductionAsset|null}
export interface ProductionShot {shot_id:string;current_shot_version_id:string|null;candidates:Candidate[];reference_assets:ProductionAsset[];adoption:Adoption|null;blockers:string[]}
export interface Production {project_id:string;project_revision:number;shots:ProductionShot[]}
async function request<T>(path:string,body?:unknown):Promise<T> {
  return sharedRequest<T>(path,body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : undefined);
}
export const productionApi={
  read:(pid:string)=>request<Production>(`/projects/${pid}/production`),
  adopt:(pid:string,sid:string,body:{task_id:string;asset_id:string;expected_revision:number;expected_shot_version_id:string;expected_adoption_id:string|null})=>request<Adoption>(`/projects/${pid}/shots/${sid}/adoptions`,body),
};
