import { Info } from 'lucide-react';
import HelpTooltip from './HelpTooltip';
export type FilterOptions={enabled:boolean;min_size:number;max_size:number;min_duration:number;max_duration:number;qualities:string[];orientations:string[];include_unknown:boolean;probe_metadata:boolean;verify_after_download:boolean};
export const defaultFilters:FilterOptions={enabled:false,min_size:0,max_size:0,min_duration:0,max_duration:0,qualities:[],orientations:[],include_unknown:true,probe_metadata:true,verify_after_download:false};
export default function FileFilters({value,onChange,disabled=false}:{value:FilterOptions;onChange:(value:FilterOptions)=>void;disabled?:boolean}){
 const set=(key:keyof FilterOptions,next:unknown)=>onChange({...value,[key]:next});
 const choices=(key:'qualities'|'orientations',items:[string,string][])=>items.map(([id,label])=><label className="filter-check" key={id}><input type="checkbox" disabled={disabled} checked={value[key].includes(id)} onChange={e=>set(key,e.target.checked?[...value[key],id]:value[key].filter(x=>x!==id))}/>{label}</label>);
 return <fieldset className="file-filter-options" disabled={disabled}>
  <legend>File filters</legend>
  <div className="filter-heading"><label className="filter-check"><input type="checkbox" checked={value.enabled} onChange={e=>set('enabled',e.target.checked)}/>Filter files</label><HelpTooltip label="How file filters work" icon={<Info size={16}/>}>Settings provide defaults; changes here apply to this download. No checked qualities or orientations means any. Quality uses the shorter displayed edge, including portrait videos. For yt-dlp, quality checkboxes choose the best matching available version within Maximum video quality. Other predicates check that selected version. Missing details are inspected with bounded reads before each transfer. Preview inspection is limited, so some entries remain pending until the job runs. Filters use job staging. Optional checking after download removes rejected files before publication or archiving. Size limits apply to all files; duration, quality and orientation apply to videos.</HelpTooltip></div>
  {value.enabled&&<>
   <div className="filter-group"><span>Orientation</span>{choices('orientations',[['landscape','Landscape'],['portrait','Portrait'],['square','Square']])}</div>
   <div className="filter-group"><span>Quality</span>{choices('qualities',[['sd','SD'],['720p','HD 720'],['1080p','HD 1080'],['1440p','1440p'],['4k','4K'],['8k','8K']])}</div>
   <div className="form-grid">
    <label>Minimum size (MiB)<input type="number" min={0} max={953674} step="any" value={value.min_size/1048576} onChange={e=>set('min_size',Math.round(Number(e.target.value)*1048576))}/></label>
    <label>Maximum size (MiB)<input type="number" min={0} max={953674} step="any" value={value.max_size/1048576} onChange={e=>set('max_size',Math.round(Number(e.target.value)*1048576))}/></label>
    <label>Minimum duration (minutes)<input type="number" min={0} max={525600} step="any" value={value.min_duration/60} onChange={e=>set('min_duration',Number(e.target.value)*60)}/></label>
    <label>Maximum duration (minutes)<input type="number" min={0} max={525600} step="any" value={value.max_duration/60} onChange={e=>set('max_duration',Number(e.target.value)*60)}/></label>
   </div>
   <small>0 means no limit.</small>
   <div className="filter-group"><label className="filter-check"><input type="checkbox" checked={value.probe_metadata} onChange={e=>set('probe_metadata',e.target.checked)}/>Inspect missing video metadata</label><label className="filter-check"><input type="checkbox" checked={value.verify_after_download} onChange={e=>set('verify_after_download',e.target.checked)}/>Check completed downloads before publishing</label><label className="filter-check"><input type="checkbox" checked={value.include_unknown} onChange={e=>set('include_unknown',e.target.checked)}/>Include files with unknown metadata</label></div>
  </>}
 </fieldset>;
}
