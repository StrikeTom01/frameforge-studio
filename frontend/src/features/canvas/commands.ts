export interface GraphNode { id:string; type:string; type_version:number; config:Record<string,unknown>; position:{x:number;y:number} }
export interface GraphEdge { id:string; source:string; source_port:string; target:string; target_port:string; order:number }
export interface GraphDraft { nodes:GraphNode[]; edges:GraphEdge[] }
export interface PortSpec { id:string; label?:string; type:string; required?:boolean; multiple?:boolean }
export interface NodeSpec { type:string; type_version:number; label:string; description:string; inputs:PortSpec[]; outputs:PortSpec[]; config_fields:Array<{key:string;label:string;type:string;required?:boolean;kind?:string;options?:Array<{value:string;label:string}>}> }
export interface GraphHistory { past:GraphDraft[]; present:GraphDraft; future:GraphDraft[] }
export function definitionFingerprint(g:GraphDraft):string {
 return JSON.stringify({nodes:g.nodes.map(n=>[n.id,n.type,n.type_version,Object.entries(n.config).sort(([a],[b])=>a.localeCompare(b))]),edges:g.edges.map(e=>[e.id,e.source,e.source_port,e.target,e.target_port,e.order])});
}

export function removeNode(graph:GraphDraft,id:string):GraphDraft {
 return {nodes:graph.nodes.filter(n=>n.id!==id),edges:graph.edges.filter(e=>e.source!==id&&e.target!==id)};
}
export function duplicateNode(graph:GraphDraft,id:string,newId:string):GraphDraft {
 if(graph.nodes.length>=100)throw Error('最多添加100个节点');
 if(graph.nodes.some(n=>n.id===newId))throw Error('节点标识重复');
 const n=graph.nodes.find(n=>n.id===id);if(!n)return graph;
 // Explicit definition fields only. Never copy runtime identity or outputs.
 const copy:GraphNode={id:newId,type:n.type,type_version:n.type_version,config:structuredClone(n.config),position:{x:n.position.x+48,y:n.position.y+48}};
 return {nodes:[...graph.nodes,copy],edges:graph.edges};
}
export function connectionError(graph:GraphDraft,edge:GraphEdge,registry:NodeSpec[]):string {
 if(edge.source===edge.target)return '节点不能连接自身';
 if(graph.edges.length>=200)return '最多连接200条边';
 if(graph.edges.some(e=>e.source===edge.source&&e.target===edge.target&&e.source_port===edge.source_port&&e.target_port===edge.target_port))return '这条连接已存在，不能重复添加';
 const source=graph.nodes.find(n=>n.id===edge.source),target=graph.nodes.find(n=>n.id===edge.target);
 const out=registry.find(t=>t.type===source?.type)?.outputs.find(p=>p.id===edge.source_port);
 const input=registry.find(t=>t.type===target?.type)?.inputs.find(p=>p.id===edge.target_port);
 if(!out||!input)return '连接的节点或端口不存在';
 if(out.type!==input.type)return `端口类型不匹配：${out.type} → ${input.type}`;
 if(!input.multiple&&graph.edges.some(e=>e.target===edge.target&&e.target_port===edge.target_port))return '此输入端口只能连接一个来源';
 const pending=[edge.target],seen=new Set<string>();
 while(pending.length){const id=pending.pop()!;if(id===edge.source)return '连接会产生循环，请调整依赖方向';if(seen.has(id))continue;seen.add(id);for(const e of graph.edges)if(e.source===id)pending.push(e.target);}
 return '';
}
export function recordChange(h:GraphHistory,next:GraphDraft):GraphHistory {
 if(JSON.stringify(h.present)===JSON.stringify(next))return h;
 return {past:[...h.past,h.present].slice(-60),present:next,future:[]};
}
export function undo(h:GraphHistory):GraphHistory {return h.past.length?{past:h.past.slice(0,-1),present:h.past[h.past.length-1],future:[h.present,...h.future]}:h;}
export function redo(h:GraphHistory):GraphHistory {return h.future.length?{past:[...h.past,h.present],present:h.future[0],future:h.future.slice(1)}:h;}
export function parseGraphImport(text:string):GraphDraft {
 let value:Record<string,unknown>;try{value=JSON.parse(text);}catch{throw Error('JSON 文件格式无效');}
 if(!value||value.schema_version!==1)throw Error('不支持该画布版本');
 if(!Array.isArray(value.nodes)||!Array.isArray(value.edges))throw Error('JSON 必须包含节点和连线数组');
 if(value.nodes.length>100||value.edges.length>200)throw Error('画布上限为100节点、200条连线');
 for(const n of value.nodes){if(!n||typeof n.id!=='string'||typeof n.type!=='string'||n.type_version!==1||!n.config||typeof n.config!=='object'||Array.isArray(n.config)||!Number.isFinite(n.position?.x)||!Number.isFinite(n.position?.y))throw Error('节点定义不完整');}
 for(const e of value.edges){if(!e||!['id','source','target','source_port','target_port'].every(k=>typeof e[k]==='string'))throw Error('连线定义不完整');}
 // Backend validates strict config keys, owned references, ports and topology
 // before the caller replaces the local draft. This parser never persists.
 return {nodes:value.nodes as GraphNode[],edges:value.edges as GraphEdge[]};
}
