export function shotDraft(shot: {id:string;prompt:string;camera:string;duration_sec:number}) {
  return {selectedShot:shot.id,prompt:[shot.prompt,shot.camera].filter(Boolean).join('；'),duration:shot.duration_sec};
}
export function taskShotId(task: {parameters?:Record<string,unknown>}) {
  return typeof task.parameters?.shot_id === 'string' ? task.parameters.shot_id : '';
}
