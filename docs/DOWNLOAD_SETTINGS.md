# Download settings

Settings → Download engine contains the global defaults. Changes apply when a
worker starts, not to already running downloads. Existing media is never moved.
The chosen destination path and destination organisation override are saved when
a job is submitted, including API jobs.

## Organisation

- **Organised** uses the extractor's native directory structure.
- **Flat** saves directly in the selected destination.
- **Flat with gallery name** also saves directly in the destination, with names
  such as `Summer gallery - original_filename.jpg`. The gallery title is taken
  from available album/gallery/playlist metadata. Missing titles fall back to the
  native filename. Unsafe filename characters are sanitised and excessively long
  names shortened with a stable hash. No title can create a directory or escape
  the selected destination. Custom filename templates are still prefixed.
- **Custom** uses the shared directory components, one per line, and optional
  filename template. Fields must exist in the source extractor's metadata.

Each destination has an organisation selector in Destinations → Edit. **Use
global / website default** follows normal defaults. An explicit destination mode
wins over the website rule and global mode. The override is saved with each job;
changing the destination later affects new submissions, not queued jobs. Custom
mode uses the shared directory template.

Archives remain scoped to destination IDs. Changing naming/layout does not force
archived files to download again or rearrange existing files. Flat naming can
cause collisions if your own filename template omits unique source identifiers.
Keep native filenames where possible.

## Video preferences

These options apply to videos handled by yt-dlp, not direct image/video HTTP
files. Maximum quality supports best available, 1080p, 720p or 480p. A height cap
selects streams at or below that size; it does not upscale/downscale or transcode.
If no suitable stream exists, the engine reports failure rather than silently
exceeding the cap. **Prefer MP4** prefers available MP4/M4A streams and falls back
to another available format; it is not a promise to convert every source to MP4.
FFmpeg joins separate audio/video streams as before.

**First / single video only** processes the first video in a playlist (or the
selected video when the site offers that choice). **Entire playlist** follows all
available videos. Ordinary image galleries are unaffected by this video-only
setting.

Subtitles may be off, published subtitles only, or published plus automatic
captions. Enter language codes such as `en, en-US`. Only tracks supplied by the
site are downloaded, as separate subtitle files. No caption generation or
translation is performed. Subtitle sidecars do not count as additional media
files in the job's file counter.

## Filters and limits

Choose all media, images, videos, or an extension allowlist. Extensions are entered
without dots, separated by commas. Filters use extractor metadata; unknown
extensions are excluded when filtering. Excluded files are not archived, so a
later job with different filters can retrieve them. Album totals still describe
the source album, including files excluded by filters.

Maximum new files per job excludes archived/existing skips; 0 is unlimited.
The limit spans gallery-dl child jobs in the same worker. Maximum file size is
entered in MiB; 0 is unlimited. Known oversized HTTP/video files are rejected by
the engine. Stream progress also checks the limit, and finalisation checks the
actual media size before recording success. Files that exceed the limit after
starting can leave partial data for inspection or a later retry with a larger
limit; they are not finalised or archived. Retrying does not automatically delete
partial data. Subtitles are not covered by the media-size limit.

## Daily hours and restart recovery

Daily hours gate starting queued jobs, using the container's `TZ` timezone.
Overnight windows work (e.g. 22:00–06:00); equal start/end means all day. Active
jobs finish normally outside the window. There is no browser dependency.

Automatic recovery is off by default. When enabled, startup requeues interrupted
jobs, resets attempt progress, and uses the same destination archive and partial
files. Previously completed media is skipped. `.part` downloads are enabled;
resumption depends on the source supporting it. No resumption guarantee is made
for expired links, changed media or unsupported server Range responses.

## Website defaults

The Advanced website section can override organisation, filename template,
request delay, retries, timeout and rate limit. Enter a hostname such as
`bunkr.cr`, not a full URL. Rules apply to that hostname and subdomains; the most
specific matching hostname wins. Matching uses the submitted URL's hostname,
not a redirected CDN or gallery-dl category name. Empty controls inherit global
values. A destination's explicit organisation mode has the final say.

All options are validated and translated by Magpie. Arbitrary gallery-dl/yt-dlp
configuration, executable hooks, shell commands and external filesystem paths
remain unavailable.

## Changing a destination path

Edit the container path under Destinations → Edit, with typing, autocomplete or Browse. The target must already exist and be writable under a permitted download root. Finish or cancel active jobs before changing it. Files stay in their original folder. New jobs use a fresh archive for the new path; history and retries keep their original path and archive.


## In Progress storage

New jobs default to **Publish only when the whole download completes**. Settings → Download engine → More download options → In Progress storage lets you browse/type a dedicated container folder. Leave the location empty to use `<destination>/.magpie-in-progress/<job-id>/`; each job is isolated. Disable the option to restore immediate per-file publication. Settings changes affect new jobs, while queued/failed jobs retain their staging and destination snapshots. Existing jobs without a snapshot adopt the current setting when first executed after upgrading.

A custom location must already exist, be writable, and sit inside an explicitly permitted root. A destination cannot be inside In Progress storage. For a separate Docker bind mount, uncomment the `/in-progress` volume in Compose, set `IN_PROGRESS_PATH` to the host directory and include `/in-progress` in `MAGPIE_DOWNLOAD_ROOTS`; give the configured container UID/GID write access. Then select `/in-progress` in settings. No additional mount is needed for the default hidden folder.

Files retain normal extensions inside staging once their `.part` transfer finishes, allowing video merging and subtitles to work normally. If downloading fails, is cancelled or is interrupted, completed and partial files remain there for retry. Each job keeps its native archive under `/config/archives/<destination-archive>/jobs/<job-id>/`; entries reach the shared destination archive only after publication. Thus an unfinished job cannot make a separate job skip unpublished files. Existing destination archives still prevent repeat downloads. Archives describe files retrieved successfully; do not manually remove staged files while a job is recoverable.

After a successful engine run, the job remains `downloading` with `phase: "publishing"` until all files are published and the shared archive commits. The interface shows **Publishing**. File/album percentages still describe downloads and may reach 100 before publication completes. Publication has no invented percentage or speed.

On the same filesystem, files publish via fast, non-overwriting hard links before staging copies are removed. Across filesystems, complete files copy to hidden `.magpie-transfer-<job-id>` files in the target directory, sync and then publish atomically per file. This needs space on both disks. The destination filesystem must support hard links. Existing files with identical contents are accepted when retrying an interrupted publication; conflicting contents fail safely without replacement. Failed publication keeps the source files, though any files already published remain visible. Albums publish per file, including organised layouts; publication of an entire album is not atomic.

Exclude `.magpie-in-progress`, custom staging storage and `.magpie-transfer-*` from library scans. Deleting a job or clearing history also removes its In Progress files, including partial transfers and completed but unpublished files. Published media and archives are kept. Cancel active jobs first. Automatic history expiry retains the record while a staging folder remains, so it can be retried or explicitly deleted. Removing a destination still never deletes files. Existing orphaned folders without history records require separate review.


## Pixeldrain availability

Pixeldrain album progress uses its native list file count, including unavailable items. If the service flags a file as requiring a CAPTCHA or otherwise unavailable, Magpie reports that reason and keeps the job incomplete. With whole-job staging enabled, completed files remain in In Progress for retry; they are not discarded or published as a complete album. The terminal gallery-dl command can download available files before ultimately exiting with an error for a blocked item. Retry after the website restriction clears; native archives skip previously completed transfers.


## Filename tags in the interface

The download form has an optional **Tag** and **Prefix/Suffix** selector immediately before **Pluck**. A tag is literal text (up to 100 characters), uses the existing API filename-field mechanism and is inserted before the extension when used as a suffix. The URL and tag clear after successful submission. The chosen position remains selected for the next submission.

Use the tag icon on an active download card to amend or clear the tag, or change its position. Other API-provided filename fields are preserved. These edits leave in-flight temporary filenames alone. With In Progress storage, the latest tag is applied to the whole staged job at publication, including matching subtitle filenames. With immediate saving, it applies to the current and remaining files; earlier published filenames are unchanged. Editing locks once publication starts. Fields and stable transfer naming snapshots are persisted in SQLite, with private control files under `/config/job-controls` and per-job filename maps in the archive directory.

Failed downloads using In Progress storage offer **Finish with available files** (folder with arrow icon). This publishes completed files and records the album as **Partially complete**, without retrying the failed media. Partial files remain in In Progress. A normal **Retry** still attempts to retrieve the missing files instead.

Job cards distinguish **previously downloaded** (archive hits or existing files) from deliberately **skipped** items. Jobs finished with missing files display **Partially complete**.

### Protected download links

Use the **key** button beside the URL field to enter an optional gallery or file password before Pluck. The field is masked and cleared after the job is accepted. Queued or failed jobs have a key button to set, replace or remove their saved password; retry a failed job after saving. Cancel a running job before replacing its password. This works where the website's download engine supports link passwords, including Filester files and folders. It does not unlock encrypted ZIP/RAR archives.


## Archive extraction

Enable **Extract downloaded archives** in Settings to unpack ZIP, 7z, RAR and TAR archives (including gzip, bzip2, xz and zstd compressed TAR). Supported multipart RAR and split 7z/ZIP volumes are grouped by their original filenames. All volumes must be available; some archive variants are unsupported. Encrypted archives are unsupported. The protected-link password is not an archive password.

Extraction is off by default. When enabled, **Remove archives after successful extraction** defaults to on. Turn it off to keep both archives and extracted files. Every archive set must extract successfully before any original archives are removed. Organised and custom layouts create a folder per archive, preserving internal directories. Flat puts all extracted files directly in the destination. Flat with gallery name also prefixes each extracted filename with the gallery title when available, otherwise it uses the plain filename. User tags apply afterwards as the selected prefix or suffix. Duplicate flattened filenames stop extraction and keep the originals; files are never silently overwritten. Nested archives are kept as files. Existing files are never overwritten with different contents.

These settings are captured when a job is created and retained for retries. They do not process existing destination files. Extraction always uses the job’s In Progress folder, even when immediate publication is selected. Files move to the destination after extraction succeeds. Failed extraction retains staging data and originals for retry or history deletion.

Defaults limit extraction to 100 GiB, 10,000 entries (files and folders), and 60 minutes per job. These limits are configurable. Unsafe paths, links, special files, incomplete volumes and corrupt data are rejected. Extraction requires additional disk space alongside the downloaded archives.

Download file/album progress continues to describe the source download. The `extracting` phase and `extracted_files` / `extracted_bytes` counters describe extraction separately; Magpie does not invent an extraction percentage.


## File filters

Configure defaults under Settings → More download options → File filters. The download form offers the same checkboxes and ranges for per-job overrides. Choose orientations and quality buckets, plus optional minimum/maximum file size and duration. Empty checkbox groups and zero bounds mean any/unlimited. Filters are off by default and new jobs capture their own settings for retries.

Magpie uses native metadata when available and bounded partial reads to inspect missing video dimensions and duration. Preview inspection is deliberately limited; unknown entries may be checked when the background job reaches them. The Include files with unknown metadata checkbox controls unresolved values. Enabled filters always use job-specific In Progress storage, and size limits are rechecked against actual completed temporary files. Check completed downloads before publishing enables a full-file video inspection fallback; excluded files are deleted before publication and are never archived as successful downloads.

Quality means the shorter displayed edge, including portrait videos. For YouTube/yt-dlp, quality checkboxes prefer the best matching available version within Maximum video quality. Size, duration and orientation then filter that selected version. Filtered counters remain separate from previous downloads and other skips. API details and limits are in [API documentation](API.md#file-filters-and-metadata-inspection).
