import FileFilters, { defaultFilters, FilterOptions } from "./FileFilters";
import AlbumPicker, { AlbumPreview } from "./AlbumPicker";
import HelpTooltip from "./HelpTooltip";
import DestinationPicker from "./DestinationPicker";
import { useState, useEffect, useRef } from "react";
import { ArrowDownToLine, ArrowUpRight, Folder, LoaderCircle, ShieldCheck, Link2, Clipboard, Info, KeyRound, X } from "lucide-react";
import { api, Destination } from "../services/api";
export default function DownloadForm({
  destinations,
  filterDefaults,
  onCreated,
  onManage,
}: {
  destinations: Destination[];
  filterDefaults?: FilterOptions;
  onCreated: () => void;
  onManage: () => void;
}) {
  const [url, setUrl] = useState(""),
    [destination, setDestination] = useState(""),
    [tag, setTag] = useState(""),
    [password, setPassword] = useState(""),
    [showPassword, setShowPassword] = useState(false),
    [position, setPosition] = useState<"start" | "end">("start"),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [filters,setFilters]=useState<FilterOptions>(()=>({...defaultFilters,...filterDefaults}));
  const [filtersChanged,setFiltersChanged]=useState(false);
  useEffect(()=>{if(!filtersChanged)setFilters({...defaultFilters,...filterDefaults});},[filterDefaults,filtersChanged]);
  type Submission={file_filters?:FilterOptions;url:string;destination_id:string;password?:string;custom_fields?:{tag:string};filename_position?:"start"|"end"};
  const [pending,setPending]=useState<{body:Submission;preview:AlbumPreview|null;error:string}|null>(null);
  const [submitting,setSubmitting]=useState(false);
  const generation=useRef(0);
  const remaining=useRef<Submission[]>([]);
  const active=useRef<Submission|null>(null);
  const locked=busy||submitting||pending!==null;
  function closePicker(){
    generation.current++;
    setUrl([...(active.current?[active.current.url]:[]),...remaining.current.map(body=>body.url)].join(", "));
    remaining.current=[];active.current=null;setPending(null);setBusy(false);
  }
  async function enqueue(body:Submission,preview?:AlbumPreview|null,ids?:string[]){
    setSubmitting(true);setError("");
    try{
      await api("/downloads","POST",{...body,...(ids?{preview_id:preview?.preview_id,selected_files:ids}:{})});
      onCreated();
      const next=remaining.current.shift();
      if(next){setUrl([next.url,...remaining.current.map(item=>item.url)].join(", "));await listAlbum(next);}
      else {active.current=null;setUrl("");setTag("");setPassword("");setShowPassword(false);setPending(null);}
    }catch(e){const message=(e as Error).message;setPending(current=>current?{...current,error:message}:current);setError(message);}
    finally{setSubmitting(false);}
  }
  async function listAlbum(body:Submission){
    active.current=body;
    const id=++generation.current;
    setBusy(true);setError("");setPending({body,preview:null,error:""});
    try{
      const preview=await api<AlbumPreview>("/downloads/preview","POST",{url:body.url,...(body.password?{password:body.password}:{}),...(body.file_filters?{file_filters:body.file_filters}:{})});
      if(generation.current!==id)return;
      if(preview.single_file){setPending(null);await enqueue(body);}
      else setPending({body,preview,error:""});
    }catch(e){if(generation.current===id)setPending({body,preview:null,error:(e as Error).message});}
    finally{if(generation.current===id)setBusy(false);}
  }
  useEffect(() => {
    if (!destinations.some((d) => d.id === destination))
      setDestination(
        destinations.find((d) => d.is_default)?.id || destinations[0]?.id || "",
      );
  }, [destinations, destination]);
  return (
    <section className="download-panel">
      <div className="panel-top">
        <span>
          <span className="accent-icon">
            <Link2 size={17} />
          </span>{" "}
          A new find
        </span>
        <span>PASTE. PICK. PLUCK.</span>
      </div>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (locked) return;
          const urls=url.split(",").map(value=>value.trim()).filter(Boolean);
          if(!urls.length)return;
          if(urls.some(value=>{try{return !["http:","https:"].includes(new URL(value).protocol);}catch{return true;}})){
            setError("Enter valid HTTP or HTTPS links, separated by commas.");return;
          }
          const bodies=urls.map(url=>({url,destination_id:destination,...(filterDefaults||filtersChanged?{file_filters:filters}:{}),...(password?{password}:{}),...(tag.trim()?{custom_fields:{tag:tag.trim()},filename_position:position}:{})}));
          remaining.current=bodies.slice(1);
          await listAlbum(bodies[0]);
        }}
      >
        <label className="url-label" htmlFor="download-url">
          What caught your eye?
        </label>
        <div className="url-control">
          <Link2 size={21} />
          <input
            id="download-url"
            type="text"
            inputMode="url"
            disabled={locked}
            placeholder="Paste links to images, galleries, or profiles, separated by commas…"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            required
            autoComplete="off"
          />
          <button type="button" className="icon-button" title="Download password" aria-label="Download password" aria-expanded={showPassword} aria-controls="download-password-field" onClick={()=>setShowPassword(!showPassword)} disabled={locked}><KeyRound size={18}/></button>
          <button
            disabled={locked}
            className="paste-button icon-button" title="Paste URL" aria-label="Paste URL"
            type="button"
            onClick={async () => {
              try {
                setUrl(await navigator.clipboard.readText());
              } catch {
                setError(
                  "Use Ctrl+V or your device’s paste action in the URL field.",
                );
              }
            }}
          >
            <Clipboard size={18} />
          </button>
        </div>
        {showPassword && <div className="download-password-field" id="download-password-field">
          <label htmlFor="download-password">Download password (optional)</label>
          <input id="download-password" type="password" value={password} onChange={e=>setPassword(e.target.value)} maxLength={256} autoComplete="off" disabled={locked} placeholder="Password for this gallery or download link"/>
          <HelpTooltip label="About download passwords" icon={<Info size={16}/>}>For password-protected links supported by the download engine. This is separate from your Magpie sign-in password. Saved privately for retries; never returned by the API.</HelpTooltip>
        </div>}
        <div className="download-controls">
          <DestinationPicker disabled={locked} destinations={destinations} value={destination} onChange={setDestination} />
          <span className="selected-path">
            {destinations.find((d) => d.id === destination)?.path || (
              <button type="button" className="text-button" onClick={onManage}>
                Add your first destination <ArrowUpRight size={13} />
              </button>
            )}
          </span>
          <div className="filename-tag-controls">
            <div className="filename-tag-field">
              <div className="filename-tag-label"><label htmlFor="download-tag">Tag <span>(optional)</span></label><HelpTooltip label="About filename tags" icon={<Info size={14}/>}>Add this tag to every filename in the download. Prefix: tag - filename.ext. Suffix: filename - tag.ext. The extension is preserved; unsafe filename characters are sanitised.</HelpTooltip></div>
              <input id="download-tag" value={tag} onChange={e => setTag(e.target.value)} placeholder="Add a filename tag…" maxLength={100} disabled={locked} autoComplete="off" />
            </div>
            <label className="filename-tag-position" htmlFor="download-tag-position">Position<select id="download-tag-position" value={position} onChange={e => setPosition(e.target.value as "start" | "end")} disabled={locked}><option value="start">Prefix</option><option value="end">Suffix</option></select></label>
          </div>
          <button
            className="primary pluck"
            disabled={locked || !destination || !url.trim()}
          >
            {busy ? (
              <LoaderCircle className="spin" size={18} />
            ) : (
              <ArrowDownToLine size={18} />
            )}{" "}
            Pluck
          </button>
        </div>
        <FileFilters value={filters} disabled={locked} onChange={value=>{setFilters(value);setFiltersChanged(true);}}/>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
      </form>
      {pending&&!pending.preview&&!pending.error&&<div className="button-row" role="status"><span>Checking files…</span><button type="button" className="icon-button" title="Cancel" aria-label="Cancel" onClick={closePicker}><X size={18}/></button></div>}
      {pending&&(pending.preview||pending.error)&&<AlbumPicker key={pending.preview?.preview_id||"listing"} preview={pending.preview} error={pending.error} busy={submitting} onClose={closePicker} onRetry={()=>listAlbum(pending.body)} onConfirm={ids=>enqueue(pending.body,pending.preview,ids)}/>}
      <div className="panel-note">
        <ShieldCheck size={13} /> Images, galleries, videos & more. Supported by
        gallery-dl. <span>Your files stay on your NAS.</span>
      </div>
    </section>
  );
}
