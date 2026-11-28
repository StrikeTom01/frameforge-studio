import { HttpError } from './client';

/** A network error/5xx is not proof of rejection. Preserve its original intent.
 * A definitive 4xx may still have a durable receipt: look that up first.
 */
export async function submitWithReceipt<T>(submit:()=>Promise<T>,lookup:()=>Promise<T>,rejected:()=>void):Promise<T>{
 try{return await submit();}
 catch(error){
  if(error instanceof HttpError && error.httpStatus>=400 && error.httpStatus<500){
   try{return await lookup();}
   catch(check){if(check instanceof HttpError && check.httpStatus===404)rejected();}
  }
  throw error;
 }
}
