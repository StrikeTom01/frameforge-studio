import type { GenerationTask } from '../../api/client';
export function ImageTaskResult({task}:{task:GenerationTask}){
 const images=task.result.outputs?.filter(o=>o.state==='available'&&o.preview_url)??[];
 return images.length?<div className="image-candidates">{images.map(o=><figure key={o.id}><img src={o.preview_url!} alt="图像生成任务成果"/><figcaption>{o.width} × {o.height}</figcaption><a href={o.preview_url!} download>下载图片</a></figure>)}</div>:<div className="empty-state">{task.status.includes('failed')?'图像任务失败，查看下方错误':'图片尚未完成下载与校验'}</div>;
}
