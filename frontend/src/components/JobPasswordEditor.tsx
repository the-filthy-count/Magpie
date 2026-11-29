import { useEffect, useRef, useState } from 'react';
import { Check, Info, LoaderCircle, Trash2, X } from 'lucide-react';
import { api, Job } from '../services/api';
import HelpTooltip from './HelpTooltip';

export default function JobPasswordEditor({job,onClose,onSaved}:{job:Job;onClose:()=>void;onSaved:()=>void}) {
 const dialog=useRef<HTMLDialogElement>(null);
 const [password,setPassword]=useState('');
 const [busy,setBusy]=useState(false),[error,setError]=useState('');
 useEffect(()=>{dialog.current?.showModal();},[]);
 async function save(value:string|null){
  if(busy)return;setBusy(true);setError('');
  try{await api(`/downloads/${job.id}/password`,'PATCH',{password:value});setPassword('');onSaved();onClose();}
  catch(e){setError((e as Error).message);}finally{setBusy(false);}
 }
 return <dialog ref={dialog} className="folder-dialog tag-dialog" aria-labelledby={`password-title-${job.id}`} onCancel={e=>{e.preventDefault();if(!busy)onClose();}}>
  <div className="folder-dialog-heading"><h2 id={`password-title-${job.id}`}>Download password</h2><HelpTooltip label="About saved download passwords" icon={<Info size={17}/>}>For a protected gallery or download link, where supported by the engine. Saved passwords are never displayed. A replacement applies when the job next starts. Retry the job after saving if it has failed.</HelpTooltip><button type="button" className="icon-button" aria-label="Close password editor" onClick={onClose} disabled={busy}><X size={17}/></button></div>
  <form onSubmit={e=>{e.preventDefault();void save(password);}}>
   <label htmlFor={`job-password-${job.id}`}>{job.has_password?'Replace password':'Password'}</label>
   <input id={`job-password-${job.id}`} type="password" value={password} onChange={e=>setPassword(e.target.value)} maxLength={256} autoComplete="off" disabled={busy} required placeholder={job.has_password?'Enter a replacement password':'Enter the link password'}/>
   {error&&<p className="form-error" role="alert">{error}</p>}
   <div className="button-row"><button className="primary" disabled={busy||!password}>{busy?<LoaderCircle className="spin" size={17}/>:<Check size={17}/>}Save password</button>{job.has_password&&<button type="button" className="icon-button" title="Remove saved password" aria-label="Remove saved password" disabled={busy} onClick={()=>void save(null)}><Trash2 size={17}/></button>}<button type="button" className="secondary" onClick={onClose} disabled={busy}>Cancel</button></div>
  </form>
 </dialog>;
}
