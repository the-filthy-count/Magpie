import { useEffect, useRef, useState } from 'react';
import { X, LoaderCircle, ArrowDownToLine, File, ListChecks, Square, RotateCw } from 'lucide-react';
export type AlbumPreview={preview_id?:string;title:string;single_file?:boolean;files:{id:string;name:string;size:number|null;available:boolean}[]};
function sizeLabel(size:number|null){if(size===null)return '';const units=['B','KB','MB','GB'];let i=0;while(size>=1000&&i<3){size/=1000;i++;}return `${size.toFixed(i?1:0)} ${units[i]}`;}
export default function AlbumPicker({preview,error,busy,onClose,onRetry,onConfirm}:{preview:AlbumPreview|null;error:string;busy:boolean;onClose:()=>void;onRetry:()=>void;onConfirm:(ids?:string[])=>void}){
 const dialog=useRef<HTMLDialogElement>(null),[query,setQuery]=useState('');
 const [selected,setSelected]=useState<Set<string>>(()=>new Set(preview?.files.filter(f=>f.available).map(f=>f.id)||[]));
 useEffect(()=>{dialog.current?.showModal();},[]);
 const files=preview?.files||[];
 return <dialog ref={dialog} className="folder-dialog album-dialog" aria-labelledby="album-picker-title" onCancel={e=>{e.preventDefault();if(!busy)onClose();}}>
  <div className="folder-dialog-heading"><h2 id="album-picker-title">Choose files to download</h2><button type="button" className="icon-button" title="Close file selection" aria-label="Close file selection" disabled={busy} onClick={onClose}><X size={18}/></button></div>
  {!preview&&!error&&<p role="status"><LoaderCircle className="spin" size={18}/> Listing album files…</p>}
  {error&&<p className="form-error" role="alert">{error}</p>}
  {preview&&<>
   {preview.title&&<p className="album-title">{preview.title}</p>}
   <label className="sr-only" htmlFor="album-search">Search album files</label><input id="album-search" type="search" placeholder="Search files…" value={query} onChange={e=>setQuery(e.target.value)} disabled={busy}/>
   <div className="album-selection-tools"><span aria-live="polite">{selected.size} of {files.length} selected</span><button type="button" className="icon-button" title="Select all" aria-label="Select all" disabled={busy} onClick={()=>setSelected(new Set(files.filter(f=>f.available).map(f=>f.id)))}><ListChecks size={18} aria-hidden="true"/></button><button type="button" className="icon-button" title="Select none" aria-label="Select none" disabled={busy} onClick={()=>setSelected(new Set())}><Square size={18} aria-hidden="true"/></button></div>
   <div className="album-files">{files.filter(f=>f.name.toLowerCase().includes(query.toLowerCase())).map(f=><label className="album-file" key={f.id}>
    <input type="checkbox" checked={selected.has(f.id)} disabled={busy||!f.available} onChange={e=>{const checked=e.target.checked;setSelected(current=>{const next=new Set(current);if(checked)next.add(f.id);else next.delete(f.id);return next;});}}/><File size={17}/><span title={f.available?f.name:`${f.name} — Unavailable on source website`}>{f.name}{!f.available&&<small>Unavailable on source website</small>}</span><small>{sizeLabel(f.size)}</small>
   </label>)}</div>
  </>}
  <div className="button-row">
   {preview&&<button type="button" className="primary icon-button" title={`Download selected (${selected.size})`} aria-label={`Download selected (${selected.size})`} disabled={busy||!selected.size} onClick={()=>onConfirm([...selected])}>{busy?<LoaderCircle className="spin" size={18}/>:<ArrowDownToLine size={18}/>}</button>}
   {!preview&&error&&<><button type="button" className="primary icon-button" title="Download all without selection" aria-label="Download all without selection" disabled={busy} onClick={()=>onConfirm()}><ArrowDownToLine size={18} aria-hidden="true"/></button><button type="button" className="secondary icon-button" title="Retry listing" aria-label="Retry listing" disabled={busy} onClick={onRetry}><RotateCw size={18} aria-hidden="true"/></button></>}
   <button type="button" className="secondary icon-button" title="Cancel" aria-label="Cancel" disabled={busy} onClick={onClose}><X size={18} aria-hidden="true"/></button>
  </div>
 </dialog>;
}
