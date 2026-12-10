# App API

Create a named token under **Settings → API**. Copy it immediately: Magpie stores
only its SHA-256 hash. Tokens expire after 1–365 days (default 90), or never expire when you select
**Never expires** or send `"expires_days": null`. They persist across
restarts, and can be revoked individually. Changing the administrator password
revokes every app token and session. Limit: 20 active tokens.

Use HTTPS through your reverse proxy or your trusted private network. Never put
tokens in URLs, logs or client-side public code. Connect from your app's server;
cross-origin browser access is restricted. Cookie-based browser requests still
require CSRF protection; Bearer clients do not need a CSRF token.

Set `MAGPIE_URL` to your instance (e.g. `http://NAS-IP:9080`) and `MAGPIE_TOKEN`
to your app token in your integration's private environment.

```sh
# Get destination IDs
curl "$MAGPIE_URL/api/destinations" \
  -H "Authorization: Bearer $MAGPIE_TOKEN"

# Submit a gallery; response includes the job ID
curl "$MAGPIE_URL/api/downloads" \
  -H "Authorization: Bearer $MAGPIE_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"url":"https://example.com/gallery","category":"Pictures"}'

# Poll at most once per second until completed, failed, cancelled or interrupted
curl "$MAGPIE_URL/api/downloads/JOB_ID" \
  -H "Authorization: Bearer $MAGPIE_TOKEN"

# Or stream live updates
curl -N "$MAGPIE_URL/api/events" \
  -H "Authorization: Bearer $MAGPIE_TOKEN"
```

`POST /api/downloads` returns 201 (accepted into the persistent queue), 409 for an
active duplicate, 400 for invalid/unsafe URLs, or 404 for a missing destination.
The queue continues independently of connected clients.

## Choose a destination by label

Send `"category": "Pictures"` to select the destination labelled **Pictures**.
Matching ignores case and surrounding whitespace. The label must identify exactly
one configured destination. Existing `"destination_id": "DESTINATION_ID"` requests
continue to work. Supply exactly one of `category` or `destination_id` (422 if both
or neither are supplied). Unknown categories return 404; ambiguous labels return
409. Unwritable destinations return 400. No paths or directories are created from
category text. The chosen destination is saved with the job, so later renaming the
label does not redirect queued jobs or change their archive.

## Progress

| Field | Meaning |
| --- | --- |
| `file_progress_percent` | Current-file percentage (0–100), rounded to two decimals; null without a valid measured total |
| `album_progress_percent` | Album percentage (0–100) by downloaded + previously downloaded + deliberately skipped files; null without a valid known total |
| `status` | queued, downloading, completed, failed, cancelled, interrupted |
| `current_filename` | Current file, when available |
| `file_bytes`, `file_total` | Current file bytes and measured total; nullable |
| `speed` | Bytes per second, or null when unavailable |
| `bytes` | Cumulative transferred/finalized bytes for this attempt |
| `files`, `previously_downloaded`, `skipped` | Downloaded, previously downloaded, and deliberately skipped files this attempt |
| `total_files` | Known gallery size; null when unknown (Bunkr albums supported) |

These explicit percentage fields appear in individual/list REST responses and SSE
updates. For confirmed single-file jobs (`total_files: 1`), both percentages mirror the
current file byte percentage and both remain 100 once that file is downloaded or
skipped. Multi-file album progress is file-count based, not byte-weighted.
An unknown, zero or inconsistent total yields null; completion status never
fabricates a total. After a file finishes, its byte counters clear and its file
percentage becomes null until another measurable file starts, except confirmed
single-file jobs, which keep both percentages at 100.

Current file fraction: `file_bytes / file_total` only when the total is positive.
Gallery fraction: `(files + previously_downloaded + skipped) / total_files` only when the total is known
and at least the number handled. Never infer a percentage when totals are null.
Failures do not count as successful files. Retries reset attempt counters and
consult destination-specific archives to skip previously completed media.

SSE emits an initial `update`, then changed snapshots at most once per second:

```text
event: update
data: {"downloads":[{"id":"...","status":"downloading","files":6,"previously_downloaded":1,"skipped":1,"total_files":20,"bytes":123456,"speed":1024,"current_filename":"image.jpg","file_bytes":50,"file_total":100,"file_progress_percent":50.0,"album_progress_percent":40.0,"error":null}]}
```

Snapshots include the latest 200 jobs, not the entire history. Poll a specific ID
for older jobs. Unchanged snapshots send heartbeat comments. An `expired` event
closes an expired/revoked connection. Reconnect after network failures; snapshots
contain current state, without event replay. Browser `EventSource` cannot attach
Bearer headers: use `fetch` streaming, an SSE library with headers, or polling.

## Permissions and control

Tokens may access:

- `GET /api/destinations`
- `POST /api/downloads`
- `GET /api/downloads` and `GET /api/downloads/{id}`
- `POST /api/downloads/{id}/cancel` and `POST /api/downloads/{id}/retry`
- `DELETE /api/downloads/{id}` and `DELETE /api/downloads` (finished history only)
- `GET /api/events`, `/api/version`, `/api/openapi.json`

Tokens may see and control all instance downloads, including jobs from other
apps. They can delete finished history. They cannot change settings, access cookies,
browse folders or manage tokens. Invalid/expired/revoked credentials return 401; actions outside
the token's permissions return 403. Errors use `{"error":{"code":"...","message":"..."}}`.

Token management is administrator-session-only: `GET /api/tokens`,
`POST /api/tokens` with `{"name":"My app","expires_days":90}`, and
`DELETE /api/tokens/{id}`. Create/delete requests require `X-CSRF-Token`.
Omitting `expires_days` keeps the default 90-day expiry; `null` means no expiry.
Non-expiring tokens still count toward the 20-active-token limit and can be revoked
manually or by changing the administrator password.
The authenticated OpenAPI schema documents request and response models.

## Custom filename fields

Optional `custom_fields` is an object containing up to 10 named text values.
`filename_position` is `"start"` (default) or `"end"`. Values are joined with
` - ` in the JSON order supplied; field names are descriptive labels, not part
of the resulting filename. The original/native filename and extension remain.
End-position values go before the extension. For example:

```sh
curl "$MAGPIE_URL/api/downloads" \
  -H "Authorization: Bearer $MAGPIE_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{
    "url": "https://example.com/gallery",
    "category": "Pictures",
    "custom_fields": {"creator": "Alice", "collection": "Nature"},
    "filename_position": "end"
  }'
```

`original.jpg` becomes `original - Alice - Nature.jpg`; choosing `"start"`
produces `Alice - Nature - original.jpg`. Flat-with-gallery-name mode combines
both, for example `Summer gallery - original - Alice - Nature.jpg`.

Names must start with a letter and contain at most 40 ASCII letters, numbers,
spaces, underscores or hyphens. Values must be non-empty strings of up to 100
characters. Values are literal, never executable templates or paths. Unsafe
filename characters are replaced, and long names shortened with a stable hash.
The selected destination remains the filesystem boundary.

Fields and position are returned in REST job responses and SSE updates, stored
in history and retained by retries/restarts. They do not override extractor
metadata, alter directory templates or change the archive identity. Sending the
same album to the same destination with different custom labels still skips
archived media; it does not create another copy or rename existing files.


## Delete history

Existing API tokens can delete terminal jobs: completed, partially complete, failed, cancelled or
interrupted. Removing one entry returns 200 with `{"ok":true}`; active jobs return
409 and unknown IDs return 404. Clearing all history returns 200 and leaves queued
and downloading jobs untouched. Job deletion and clearing history remove each selected job's In Progress directory, including partial files and completed but unpublished files. Published media and archive databases are kept. Cleanup is confined to the saved job directory under the permitted roots; symlink escapes, published destinations and other jobs are protected. If cleanup fails, the API returns `409` and keeps the history record for retry. A bulk cleanup can have removed some selected staging files before a failure; its records remain so cleanup can be retried. Deletion intent is persisted as `cleanup_pending: true` before any files are removed. These entries display **Deletion pending**, cannot be retried as downloads or published, and are excluded from automatic restart recovery and history expiry. Retry DELETE to finish cleanup. Automatic history expiry retains entries while staging folders remain, rather than orphaning or silently deleting their files. Bearer requests do not require a CSRF token.

```sh
# Delete one finished history entry
curl -X DELETE "$MAGPIE_URL/api/downloads/JOB_ID" \
  -H "Authorization: Bearer $MAGPIE_TOKEN"

# Clear all finished history, keeping active jobs
curl -X DELETE "$MAGPIE_URL/api/downloads" \
  -H "Authorization: Bearer $MAGPIE_TOKEN"
```


### Staged publication

Settings include `publish_when_complete` (default `true`) and `in_progress_path` (default `""`, meaning a hidden folder per destination). These settings require an administrator session. `JobView.staging_path` is the immutable per-job staging folder, `""` for immediate publication, or `null` for a legacy job not yet assigned. Job status remains `downloading` during publication with `phase: "publishing"`; REST and SSE expose `phase`. Treat only `status: "completed"` as confirmation that files have reached the final destination. File and album percentages describe transfer progress and can be 100 while publication is underway. Failed publication retains staged files for retry.


### Automatic engine selection

`POST /api/downloads` checks URL patterns against the installed gallery-dl extractor registry without contacting the site. A native match selects `engine: "gallery-dl"`; otherwise it selects `engine: "yt-dlp"`. Direct media URLs recognised by gallery-dl stay native. There is no separate supported-site list. Routing fields are output-only.

Job list/detail/create responses expose `engine` and `engine_extractor`; legacy jobs may initially contain nulls. The worker rechecks the installed registry at execution, reports the actual extractor (for example `bunkr`, `Youtube` or `Generic`), and pushes both fields over SSE. For queued yt-dlp jobs, `engine_extractor: null` means extraction has not started. A generic yt-dlp probe can discover embedded media but does not confirm that a website is supported; unsupported/no-media pages fail with a clear job error. A native gallery-dl authentication, permission or transfer error does not trigger a second attempt with another engine. Archives, staging and filesystem/network restrictions apply to both routes.


For confirmed single-file routes (including Filester `/d/` links), `total_files` is `1` and `album_progress_percent` mirrors `file_progress_percent` while downloading. The `files` counter always means successfully completed files, so it correctly remains `0` until the file finishes; use `total_files` for the known collection size. A folder or unknown collection is never inferred to contain one file merely because its first transfer has started.


### Server network information

`GET /api/network` requires an administrator session (app tokens cannot access it). Returns `ip`, `city`, `country`, `isp`, `checked_at`, `stale`, and `error`. IP/location/ISP/timestamp fields may be null when the provider is unavailable. Results are cached for five minutes (failed lookups for 30 seconds). The sidebar requests information once at initialisation, without polling. The lookup uses a fixed HTTPS service (ipwho.is), disables proxy-environment discovery and redirects, and never accepts arbitrary target URLs. The observed IP may differ from specific download destinations with split routing or another address family.


### Amend filename tags while a job is running

`PATCH /api/downloads/{id}` accepts `custom_fields` and/or `filename_position` (`start` or `end`) using an administrator session with CSRF, or a scoped app token. At least one field is required. `custom_fields` replaces the field dictionary; preserve any existing creator/collection values when editing only `tag`. Clear the dictionary with `{}` to remove all fields. Validation and limits match download creation. The response is the updated job, and live events report the amended metadata.

```json
{
  "custom_fields": {"creator": "Alice", "tag": "Nature"},
  "filename_position": "end"
}
```

Changes are allowed for queued/downloading jobs and jobs awaiting retry; completed jobs and active publication return 409. The temporary filename and `.part` file stay stable, so changing a tag does not restart the active transfer. With In Progress storage, the latest accepted fields apply to every staged file when published, including files completed earlier in the job and matching video subtitles. In immediate-save mode, edits apply when the current and subsequent files finish; files already saved keep their names. Publication freezes the accepted metadata before applying names, preventing accepted edits from being lost at the publication boundary. Retry retains the original transfer naming snapshot, filename map and partial files. A naming collision never overwrites another file.

### Finish an incomplete staged download

`POST /api/downloads/{id}/finish-available` accepts a failed job with In Progress storage. It queues publication of the completed files without contacting the website or retrying failed files. Session authentication (with CSRF) and API tokens are supported. Active jobs and jobs without staging return `409`.

The job uses the normal concurrency limit. On success, `status` is `partially_complete`, `finish_available` is `true`, and `phase` is `incomplete`; the UI displays **Partially complete**. Counts remain measured. When the album total is known, intentionally omitted remaining files count as skipped, so processing progress can reach 100% while the result remains partially complete. Only successfully retrieved entries are merged into the destination archive. Unfinished `.part`/`.ytdl` files remain in In Progress. Successful files use the latest filename tags, and conflicting destination files are never overwritten.


### File counters

- `files`: files successfully downloaded during this attempt.
- `previously_downloaded`: files found in the native archive or already present on disk; no new download was needed.
- `skipped`: deliberately excluded files (for example, media filters), including remaining known files omitted by **Finish with available files**. When the total is unknown, Magpie does not invent a count for missing files.

Album processing progress is `(files + previously_downloaded + skipped) / total_files`. Both REST and SSE include these counters. Existing history is migrated so its old archive/existing-file skip counts appear under `previously_downloaded`.


### Queue recovery and Filester progress

Filester folder totals use the installed extractor's native folder count, including archived files. If that count is absent or zero, Magpie counts media entries across its native pagination first, without requesting expiring download tokens. During that inventory, status stays `downloading` with `phase: "counting"`. Download tokens are resolved only during the actual transfer, and native filenames are preserved so partial files can resume. `total_files` and `album_progress_percent` are supplied through both REST and SSE once the folder is extracted. They remain unknown if no valid count is available.

A transfer that makes no progress for `MAGPIE_STALL_TIMEOUT` seconds (default 900; 0 disables) becomes `failed` with a stall error, retaining its partial files, completed files and archives for retry. Its slot becomes available to the next queued job. Speeds are cleared after 30 seconds without byte progress. During local video processing, status stays `downloading` with `phase: "processing"`; this and `publishing` are governed by the total job timeout rather than the transfer stall timer.

`GET /api/system` (administrator session only) includes `concurrency`, `active_workers`, `queue_running`, `schedule_paused`, `scheduler_error` and `scheduler_recoveries` (automatic retry attempts). Scheduler errors are retried; diagnostic messages expose only the exception type, never its potentially sensitive payload.

### Password-protected galleries and download links

Supply an optional `password` in the request body when submitting a protected link:

```json
{
  "url": "https://filester.me/f/FOLDER",
  "category": "Pictures",
  "password": "your-link-password"
}
```

`PATCH /api/downloads/{id}/password` sets or replaces a queued, failed, cancelled or interrupted job's password. Send `{"password": null}` to remove it. Administrator sessions require CSRF protection; download API tokens can use this endpoint. A running job returns `409`: cancel it, set its password, then retry. A completed or partially complete job cannot be changed.

The password is an exact string of 1–256 characters; leading/trailing spaces are preserved. NUL and line breaks are rejected. This is a gallery/file access password, separate from the Magpie administrator password or website account login. Filester files and folders are verified with the bundled gallery-dl extractor. Other gallery-dl extractors use their native password support; yt-dlp receives a video password where supported by the site. Unsupported password flows still fail normally.

REST and SSE expose only `has_password: true/false`. Password values are never returned or included in command-line arguments, environment variables, or application logs. Pending/failed job passwords are kept in the private `/config` SQLite database for retries and restarts, and cleared on successful or partial completion. Removing a job or clearing its history removes the saved password from its record. Passwords are not encrypted at rest; the database has `0600` permissions and `/config` is private.


### Archive extraction settings

`PATCH /api/settings` accepts `extract_archives` (default false), `delete_archives` (default true), `archive_max_bytes` (default 107374182400), `archive_max_files` (default 10000, including directories), and `archive_timeout` (seconds, default 3600). Administrator authentication is required. Settings apply to new jobs; retries retain their original options.

Download responses include `archive_options`, `extracted_files`, `extracted_bytes`, and the `extracting` phase. Live events include extraction counters and phase changes. File and album percentages continue to measure downloaded source files, separately from extraction.


### Choose files from an album

`POST /api/downloads/preview` accepts `{ "url": "https://pixeldrain.com/l/ALBUM", "password": "optional link password" }`. Authenticate with an administrator session (including CSRF) or a Bearer API token. Metadata listing does not download media or modify download archives. Single-file links and albums/playlists containing exactly one file return `single_file: true`; the UI queues them automatically without a selection step. Album responses contain `preview_id`, `title`, and `files` with `id`, `name`, nullable `size` in bytes, and `available`.

Submit the original URL and password to `POST /api/downloads`, along with the usual destination/category and optional tags, plus `preview_id` and a non-empty `selected_files` array containing IDs from that preview. Unavailable files cannot be selected. Preview IDs expire after 15 minutes, belong to the calling session/token, and are consumed when a job is accepted. Retrying a job retains its selection; progress totals refer to the selected files. A changed or missing selected file fails safely rather than downloading an unselected replacement.

Listings are limited to 2,000 entries, 90 seconds and two concurrent listing workers. If a complete listing is unavailable, the UI offers an explicit Download all without selection action. API submissions without preview/selection fields retain the existing whole-link behaviour. No signed media URLs or credentials are returned in previews.


### File filters and metadata inspection

Settings include a `file_filters` object. Both `POST /api/downloads/preview` and `POST /api/downloads` accept an optional object of the same shape to override defaults:

```json
{
  "file_filters": {
    "enabled": true,
    "min_size": 0,
    "max_size": 5368709120,
    "min_duration": 300,
    "max_duration": 0,
    "qualities": ["1080p", "1440p", "4k"],
    "orientations": ["landscape"],
    "probe_metadata": true,
    "verify_after_download": false,
    "include_unknown": true
  }
}
```

Sizes are bytes; durations are seconds; zero limits and empty checkbox lists mean no restriction. Quality buckets use the shorter displayed edge: SD below 720; 720p below 1080; 1080p below 1440; 1440p below 2160; 4K below 4320; 8K at or above 4320. Rotation and sample aspect ratio are respected when inspecting files. For yt-dlp, quality checkboxes prefer the highest matching available version within the existing maximum video quality setting (including 1440p, 4K and 8K). Other predicates test that selected version. If no selected quality is available, the worker filters the item without transferring an unwanted fallback.

Filters are snapshotted when queued and retained for retries. Send the same filter options in preview and creation requests; changed policies invalidate selections. Preview entries include nullable width, height, duration, orientation, quality, and `filter_match`. False means excluded; null means inspection is pending. Preview probing is limited to four files and eight seconds; pending files remain selectable and are inspected individually by the worker.

Each remote probe reads at most 2 MiB with a 30-second deadline. HTTP byte ranges fetch container headers/movie metadata; bundled ffprobe reads local data only and has no network access. Unsupported formats, hosts without usable byte ranges and probes exceeding limits remain unknown. `include_unknown` controls the final decision for missing values. Values are measured, not guessed from names or download-size estimates.

Enabled filters force job staging even when immediate-save is configured. Size bounds are always rechecked against completed temporary files. Optional `verify_after_download` also checks video measurements after transfer. Completed temporary files are inspected before native finalisation, publication and archive insertion. Rejected files are removed and counted in `filtered_files` and `skipped`, not `files` or `previously_downloaded`. Download history and live events expose `filtered_files` and the `inspecting` phase.

Size predicates apply to all downloaded files. Duration, orientation and quality apply to video files. These filters operate on source downloads before optional archive extraction; they do not inspect videos inside archives. Existing hard file-size limits continue to apply independently. No filters are enabled by default.
