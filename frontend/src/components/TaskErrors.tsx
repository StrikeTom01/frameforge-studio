export function TaskErrors({status,errors=[]}:{status:string;errors?:Array<{code?:string;message:string}>}){
 if(!errors.length)return null;
 const messages=errors.map((e,i)=><p className="task-error" key={i}>{e.code?`${e.code}: `:''}{e.message}</p>);
 return ['completed','succeeded','dry_run'].includes(status)
  ? <details className="task-error-history"><summary>已恢复 · 查看此前错误记录（{errors.length}）</summary>{messages}</details>
  : <>{messages}</>;
}
