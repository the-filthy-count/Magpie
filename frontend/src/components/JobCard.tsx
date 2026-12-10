import JobPasswordEditor from "./JobPasswordEditor";
import JobTagEditor from "./JobTagEditor";
import { useState } from "react";
import { ArrowDownToLine, Check, ChevronRight, Clock3, Folder, LoaderCircle, RefreshCw, Trash2, X, Link2, Tags, FolderOutput, KeyRound } from "lucide-react";
import { bytes, date, Job, Destination } from "../services/api";
const active = (j: Job) => ["queued", "downloading"].includes(j.status);
export default function JobCard({
  job: j,
  action,
  onUpdated,
}: {
  job: Job;
  onUpdated?: () => void | Promise<void>;
  action: (p: string, m?: string) => Promise<void>;
}) {
  const [details, setDetails] = useState(false);
  const [editingTag, setEditingTag] = useState(false);
  const [editingPassword, setEditingPassword] = useState(false);
  const filtered=j.filtered_files||0;
  const otherSkipped=Math.max(0,j.skipped-filtered);
  const previous = j.previously_downloaded ?? 0;
  const handled = j.files + j.skipped + previous;
  const measuredFile = j.file_total && j.file_bytes != null
    ? Math.min(100, (j.file_bytes / j.file_total) * 100) : null;
  const singleFile = j.total_files === 1;
  const shared = handled === 1 ? 100 : handled === 0 ? measuredFile : null;
  const pct = (j.phase === "extracting" || j.phase === "inspecting") ? null : j.file_progress_percent !== undefined ? j.file_progress_percent : singleFile ? shared : measuredFile;
  const albumPct = j.album_progress_percent !== undefined ? j.album_progress_percent : singleFile ? shared
    : j.total_files && j.total_files >= handled ? (handled / j.total_files) * 100 : null;
  return (
    <article className={"job-card " + j.status}>
      <div className={"site-icon " + (j.status === "completed" ? "done" : "")}>
        {j.status === "downloading" ? (
          <ArrowDownToLine size={21} />
        ) : ['completed','partially_complete'].includes(j.status) ? (
          j.finish_available ? <FolderOutput size={21}/> : <Check size={21} />
        ) : j.status === "queued" ? (
          <Clock3 size={21} />
        ) : (
          <Link2 size={21} />
        )}
      </div>
      <div className="job-body">
        <div className="job-top">
          <strong>{j.website}</strong>
          <span className={"status-pill " + j.status}>
            {j.status === "downloading" && (
              <LoaderCircle className="spin" size={11} />
            )}{" "}
            {j.cleanup_pending ? 'Deletion pending' : j.status === 'partially_complete' || (j.status === 'completed' && j.finish_available) ? 'Partially complete' : j.status === 'downloading' && j.phase === 'inspecting' ? 'Inspecting video' : j.phase === 'counting' ? 'Counting files' : j.status === 'downloading' && j.phase === 'extracting' ? 'Extracting' : j.status === 'downloading' && j.phase === 'processing' ? 'Processing' : j.status === 'downloading' && j.phase === 'publishing' ? 'Publishing' : j.status.charAt(0).toUpperCase() + j.status.slice(1)}
          </span>
        </div>
        <div className="job-url" title={j.url}>
          {j.url}
        </div>
        <div className="job-meta">
          <span>
            <Folder size={12} />
            {j.destination_name}
          </span>
          <span>
            {active(j) ? j.total_files ? `${j.total_files} ${j.total_files === 1 ? 'file' : 'files'} · ${j.files} completed` : `${j.files} completed` : `${j.files} ${j.files === 1 ? 'file' : 'files'}`}
            {previous ? ` · ${previous} previously downloaded` : ""}{filtered ? ` · ${filtered} filtered out` : ""}{otherSkipped ? ` · ${otherSkipped} skipped` : ""}
          </span>
          <span>
            {bytes(j.bytes)}
            {j.speed != null ? " · " + bytes(j.speed) + "/s" : ""}
          </span>
          {!!j.extracted_files && <span>{j.extracted_files} extracted · {bytes(j.extracted_bytes||0)}</span>}
          {j.custom_fields?.tag && <span title="Filename tag"><Tags size={12}/>{j.custom_fields.tag} · {j.filename_position==='end'?'suffix':'prefix'}</span>}
          {j.created_at && <span title="Date and time added (your local time)"><Clock3 size={12}/><time dateTime={j.created_at}>Added {date(j.created_at)}</time></span>}
          {!active(j) && (
            <span className="job-time">{date(j.completed_at)}</span>
          )}
        </div>

      </div>
      <div className="job-actions">
        {!j.cleanup_pending && ["queued","failed","cancelled","interrupted"].includes(j.status) && <button type="button" className="icon-button" title={j.has_password ? "Replace download password" : "Set download password"} aria-label="Set download password" onClick={()=>setEditingPassword(true)}><KeyRound size={16}/></button>}
        {!j.cleanup_pending && j.status === 'failed' && j.staging_path && <button className="icon-button" title="Finish with available files" aria-label="Finish with available files" onClick={()=>action('/downloads/'+j.id+'/finish-available')}><FolderOutput size={17}/></button>}
        {active(j) && <button type="button" className="icon-button" title={j.phase==='publishing' ? 'Tags are locked while publishing' : 'Edit filename tag'} aria-label="Edit filename tag" disabled={j.phase==='publishing'} onClick={()=>setEditingTag(true)}><Tags size={16}/></button>}
        {active(j) ? (
          <button
            title="Cancel download"
            aria-label="Cancel download"
            className="icon-button"
            onClick={() => action("/downloads/" + j.id + "/cancel")}
          >
            <X size={16} />
          </button>
        ) : !j.cleanup_pending && ["failed", "cancelled", "interrupted"].includes(j.status) ? (
          <button
            className="icon-button"
            title="Retry download"
            aria-label="Retry download"
            onClick={() => action("/downloads/" + j.id + "/retry")}
          >
            <RefreshCw size={16} />
          </button>
        ) : null}
        <button
          className="icon-button"
          title="View details"
          aria-label="View details"
          onClick={() => setDetails(!details)}
        >
          <ChevronRight size={17} className={details ? "rotated" : ""} />
        </button>
        {!active(j) && (
          <button
            className="icon-button"
            title="Delete job and staging files"
            aria-label="Delete job and staging files"
            onClick={() => action("/downloads/" + j.id, "DELETE")}
          >
            <Trash2 size={15} />
          </button>
        )}
      </div>
        {j.status === "downloading" && (
          <div className="job-progress">
            <div
              className={"progress " + (pct === null ? "indeterminate" : "")}
            >
              {pct !== null ? (
                <progress
                  max={100}
                  value={pct}
                  aria-label="Current file progress"
                />
              ) : (
                <div />
              )}
            </div>
            <small className="current-file">
              {(j.phase === "inspecting" ? "Inspecting video metadata…" : j.phase === "extracting" ? "Extracting archives…" : j.current_filename) || (j.phase === "counting" ? "Counting album files…" : "Finding media…")}
              {pct !== null && <span>Current file · {pct.toFixed(0)}%</span>}
            </small>
            <div className={"progress album-progress " + (albumPct === null ? "indeterminate" : "")}>
              {albumPct !== null ? <progress max={100} value={albumPct} aria-label="Album progress" /> : <div />}
            </div>
            <small className="current-file album-caption">
              <span>{albumPct !== null ? j.total_files === 1 ? 'Album · 1 file' : `Album · ${handled} of ${j.total_files} files` : `Overall · ${handled} files handled · total unknown`}{previous ? ` · ${previous} previously downloaded` : ""}{filtered ? ` · ${filtered} filtered out` : ""}{otherSkipped ? ` · ${otherSkipped} skipped` : ""}</span>
              {albumPct !== null && <span>{albumPct.toFixed(0)}%</span>}
            </small>
          </div>
        )}
      {details && (
        <div className="job-details">
          <dl>
            <dt>Original URL</dt>
            <dd>{j.url}</dd>
            {j.engine && <><dt>Download engine</dt><dd>{j.engine}{j.engine_extractor ? ` · ${j.engine_extractor}${j.engine_extractor === 'Generic' ? ' (generic extraction)' : ''}` : j.engine === 'yt-dlp' ? ' · checking for supported media' : ''}</dd></>}
            <dt>Destination</dt>
            <dd>{j.destination_path}</dd>
            {j.staging_path && <><dt>In Progress</dt><dd>{j.staging_path}</dd></>}
            {Object.keys(j.custom_fields||{}).length>0 && <><dt>Filename fields</dt><dd>{Object.values(j.custom_fields||{}).join(' · ')} · {j.filename_position==='end'?'suffix':'prefix'}</dd></>}
            <dt>Archive extraction</dt><dd>{j.archive_options?.extract_archives ? j.archive_options.delete_archives ? "Extract and remove archives" : "Extract and keep archives" : "Off"}</dd>
            <dt>Download password</dt><dd>{j.has_password ? "Configured" : "Not configured"}</dd>
            <dt>Queued</dt>
            <dd>{date(j.created_at)}</dd>
            <dt>Started</dt>
            <dd>{date(j.started_at)}</dd>
            <dt>Completed</dt>
            <dd>{date(j.completed_at)}</dd>
            <dt>Attempts</dt>
            <dd>{j.attempts}</dd>
          </dl>
          {j.error && <p className="form-error">{j.error}</p>}
        </div>
      )}
      {editingPassword && <JobPasswordEditor job={j} onClose={()=>setEditingPassword(false)} onSaved={()=>{void onUpdated?.();}}/>}
      {editingTag && <JobTagEditor job={j} onClose={()=>setEditingTag(false)} onSaved={()=>{void onUpdated?.();}}/>}
    </article>
  );
}
