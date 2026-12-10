import asyncio
import json
import logging
import os
import signal
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat()


async def terminate(process):
    # The parent may already have exited while a helper still holds its pipes.
    # Always clean the whole group, including helpers that ignore SIGTERM.
    try:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                pass
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await process.wait()


class Queue:
    def __init__(self, store, config):
        self.store, self.config = store, config
        self.active = {}
        self.stopping = False
        self.task = None
        self.last_cleanup = float('-inf')
        self.scheduler_error = None
        self.scheduler_recoveries = 0
    async def start(self):
        self.store.execute("UPDATE jobs SET status='interrupted', completed_at=?, error='Application restarted during download', speed=NULL WHERE status='downloading'", (now(),))
        if self.store.get('settings').get('resume_interrupted'):
            self.store.execute("UPDATE jobs SET status='queued',started_at=NULL,completed_at=NULL,error=NULL,files=0,skipped=0,filtered_files=0,previously_downloaded=0,bytes=0,speed=NULL,current_filename=NULL,file_bytes=NULL,file_total=NULL,total_files=NULL,cancel_requested=0 WHERE status='interrupted' AND cleanup_pending=0")
        self.task = asyncio.create_task(self.schedule())
    async def stop(self):
        self.stopping = True
        if self.task:
            await self.task
        await asyncio.gather(*list(self.active.values()), return_exceptions=True)
        self.active.clear()
    async def schedule(self):
        last_warning = float('-inf')
        while not self.stopping:
            try:
                for ident, task in tuple(self.active.items()):
                    if task.done():
                        failure = task.cancelled() or task.exception()
                        if failure:
                            self.store.execute("UPDATE jobs SET status='interrupted',completed_at=?,speed=NULL,error=? WHERE id=? AND status='downloading'",
                                               (now(), 'Worker stopped unexpectedly; retry to resume from retained files and archives', ident))
                            logging.getLogger('magpie.queue').warning('worker_recovered id=%s', ident)
                        self.active.pop(ident, None)
                settings = self.store.get('settings')
                if time.monotonic() - self.last_cleanup > 3600:
                    self.last_cleanup = time.monotonic()
                    if settings['retention_days']:
                        cutoff = (datetime.now(timezone.utc) - timedelta(days=settings['retention_days'])).isoformat()
                        with self.store.db() as db:
                            db.execute('BEGIN IMMEDIATE')
                            for expired in db.execute("SELECT id,staging_path FROM jobs WHERE status NOT IN ('queued','downloading') AND completed_at < ? AND cleanup_pending=0", (cutoff,)).fetchall():
                                if expired['staging_path']:
                                    try:
                                        Path(expired['staging_path']).lstat()
                                    except FileNotFoundError:
                                        pass
                                    except OSError:
                                        continue
                                    else:
                                        continue  # Keep the retry/cleanup record while staged files remain.
                                db.execute('DELETE FROM jobs WHERE id=?', (expired['id'],))
                    self.store.execute('DELETE FROM sessions WHERE expires < ?', (time.time(),))
                from app.downloads.options import schedule_allows
                while schedule_allows(settings) and len(self.active) < settings['concurrency'] and not self.stopping:
                    # Atomic status transition protects claims. A process-wide lock in
                    # main additionally prevents separate application schedulers.
                    with self.store.db() as db:
                        db.execute('BEGIN IMMEDIATE')
                        row = db.execute("SELECT * FROM jobs WHERE status='queued' AND cleanup_pending=0 ORDER BY seq LIMIT 1").fetchone()
                        if not row:
                            break
                        row = dict(row)
                        db.execute("UPDATE jobs SET status='downloading',phase='downloading',started_at=?,attempts=attempts+1,cancel_requested=0 WHERE id=?", (now(), row['id']))
                    task = asyncio.create_task(self.execute(row, settings.copy()))
                    self.active[row['id']] = task
                await asyncio.sleep(.2)
            except Exception as exc:
                # A transient DB/filesystem error must not permanently stop FIFO
                # scheduling while existing worker processes keep downloading.
                self.scheduler_error = f'{type(exc).__name__}; automatic scheduler retry enabled'
                self.scheduler_recoveries += 1
                if time.monotonic() - last_warning >= 30:
                    logging.getLogger('magpie.queue').warning('scheduler_retry reason=%s', type(exc).__name__)
                    last_warning = time.monotonic()
                await asyncio.sleep(self.config.get('scheduler_retry_delay', 1))
    async def execute(self, row, settings):
        process = None
        error = None
        try:
            from app.downloads.naming import write_control
            with self.store.db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = dict(db.execute('SELECT * FROM jobs WHERE id=?', (row['id'],)).fetchone())
                baseline = row.get('filename_baseline') or json.dumps(dict(custom_fields=json.loads(row['custom_fields']), filename_position=row['filename_position']))
                db.execute('UPDATE jobs SET filename_baseline=? WHERE id=?', (baseline, row['id']))
                control = write_control(self.config['dir'], row)
            from app.core.security import destination_path
            path = destination_path(row['destination_path'], self.config['roots'])
            archive = self.config['dir'] / 'archives' / (row.get('archive_id') or row['destination_id'])
            archive.mkdir(mode=0o700, parents=True, exist_ok=True)
            from app.downloads.staging import staging_location, prepare_staging
            staging = row.get('staging_path')
            if staging is None:
                staging = staging_location(path, row['id'], settings, self.config['roots']) if settings['publish_when_complete'] else ''
                self.store.execute('UPDATE jobs SET staging_path=? WHERE id=?', (staging, row['id']))
            published_archive = archive
            if staging:
                staging = prepare_staging(staging, path, self.config['roots'])
                archive = published_archive / 'jobs' / row['id']
                archive.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Cookie selection is domain scoped, never gallery-dl category text supplied by a URL.
            cookies = self.store.all('SELECT * FROM cookies')
            cookie = next((str(self.config['dir'] / 'cookies' / (c['id'] + '.txt')) for c in cookies
                           if row['website'] == c['website'] or row['website'].endswith('.' + c['website'])), None)
            from app.downloads.options import effective_settings
            settings = effective_settings(settings, row['website'], row.get('organisation_override'))
            from app.models.schemas import ArchiveOptions
            from app.models.schemas import FileFilters
            settings['file_filters']=FileFilters.model_validate(json.loads(row.get('file_filters') or '{}')).model_dump()
            settings.update(ArchiveOptions.model_validate(json.loads(row.get('archive_options') or '{}')).model_dump())
            if settings['extract_archives'] and not staging:
                raise ValueError('Archive extraction requires job-specific staging')
            spec = dict(url=row['url'], destination_path=path, archive=str(archive), cookie=cookie, settings=settings, custom_fields=json.loads(row.get('custom_fields') or '{}'), filename_position=row.get('filename_position') or 'start')
            spec['selected_files'] = json.loads(row['selected_files']) if row.get('selected_files') else None
            spec['password'] = row.get('download_password')
            spec['finish_available'] = bool(row.get('finish_available'))
            spec['previously_skipped'] = row.get('previously_downloaded', 0)
            spec.update(naming_control=control, filename_baseline=json.loads(baseline), job_id=row['id'])
            if staging:
                spec.update(destination_path=staging, publish_destination=path, published_archive=str(published_archive), job_id=row['id'])
            env = {k: v for k, v in os.environ.items() if k.upper() not in
                   ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','PYTHONPATH','PYTHONSTARTUP')}
            env['PYTHONDONTWRITEBYTECODE'] = '1'
            env['MAGPIE_PARENT_PID'] = str(os.getpid())
            process = await asyncio.create_subprocess_exec(
                sys.executable, '-m', 'app.downloads.worker', stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True, env=env, limit=65536)
            process.stdin.write((json.dumps(spec) + '\n').encode())
            await process.stdin.drain()
            process.stdin.close()
            last_progress = last_bytes = time.monotonic()
            phase = 'downloading'
            phase_started = last_progress
            observed = {}
            stale_after = self.config.get('speed_stale_after', 30)
            stall_timeout = self.config.get('stall_timeout', 900)
            async def events():
                nonlocal error, last_progress, last_bytes, phase, phase_started
                async for line in process.stdout:
                    try:
                        event = json.loads(line)
                        clock = time.monotonic()
                        for key in ('bytes','file_bytes','files','skipped','previously_downloaded','current_filename'):
                            if key in event and event[key] is not None and event[key] != observed.get(key):
                                observed[key] = event[key]
                                last_progress = clock
                                if key in ('bytes','file_bytes'):
                                    last_bytes = clock
                        if event.get('phase') in ('downloading','counting','processing','extracting','inspecting','publishing'):
                            if event['phase'] != phase:
                                last_progress = phase_started = clock
                            phase = event['phase']
                        if phase != 'downloading' or clock - last_bytes >= stale_after:
                            if 'speed' in event:
                                event['speed'] = None
                        if event.get('phase') == 'publishing':
                            with self.store.db() as db:
                                db.execute('BEGIN IMMEDIATE')
                                current = dict(db.execute('SELECT * FROM jobs WHERE id=?', (row['id'],)).fetchone())
                                if not current['cancel_requested']:
                                    db.execute("UPDATE jobs SET phase='publishing',speed=NULL WHERE id=?", (row['id'],))
                                    write_control(self.config['dir'], current, frozen=True)
                            continue
                        if 'error' in event:
                            error = str(event['error'])[:500]
                        allowed = {'files','skipped','filtered_files','previously_downloaded','extracted_files','extracted_bytes','bytes','speed','current_filename','file_bytes','file_total','total_files','phase','engine','engine_extractor'}
                        updates = {k: v for k, v in event.items() if k in allowed}
                        if updates:
                            self.store.execute('UPDATE jobs SET ' + ','.join(f'{k}=?' for k in updates) + ' WHERE id=?', (*updates.values(), row['id']))
                    except (ValueError, TypeError):
                        continue
            reader = asyncio.create_task(events())
            started = time.monotonic()
            try:
                while process.returncode is None:
                    state = self.store.one('SELECT cancel_requested FROM jobs WHERE id=?', (row['id'],))
                    if reader.done() and not reader.cancelled() and reader.exception():
                        error = 'Progress reporting stopped unexpectedly; retry to resume from retained files and archives'
                        await terminate(process)
                        break
                    if self.stopping or state['cancel_requested']:
                        await terminate(process)
                        break
                    idle = time.monotonic() - last_progress
                    if time.monotonic() - last_bytes >= stale_after and observed.get('_speed_cleared') != last_bytes:
                        observed['_speed_cleared'] = last_bytes
                        self.store.execute('UPDATE jobs SET speed=NULL WHERE id=? AND speed IS NOT NULL', (row['id'],))
                    if stall_timeout > 0 and phase == 'downloading' and idle >= stall_timeout:
                        error = 'Download stalled without progress; completed files and partial transfers are retained. Retry to resume.'
                        await terminate(process)
                        break
                    if phase == 'inspecting' and time.monotonic()-phase_started>45:
                        error='Video inspection exceeded its time limit; retry to resume'
                        await terminate(process)
                        break
                    if phase == 'extracting' and time.monotonic() - phase_started > settings['archive_timeout']:
                        error = 'Archive extraction exceeded its time limit; staged files are retained for retry'
                        await terminate(process)
                        break
                    if time.monotonic() - started > self.config['job_timeout']:
                        error = 'Maximum job duration reached; retry to resume using the archive'
                        await terminate(process)
                        break
                    await asyncio.sleep(.2)
                await process.wait()
                if reader.done() and not reader.cancelled() and reader.exception():
                    error = 'Progress reporting stopped unexpectedly; retry to resume from retained files and archives'
                else:
                    try:
                        await asyncio.wait_for(reader, self.config.get('reader_exit_timeout', 5))
                    except asyncio.TimeoutError:
                        error = 'Worker output stayed open after exit; helper processes were terminated. Retry to resume.'
            finally:
                if not reader.done():
                    reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)
            cancelled = self.store.one('SELECT cancel_requested FROM jobs WHERE id=?', (row['id'],))['cancel_requested']
            if process.returncode and not error and not cancelled and not self.stopping:
                error = f'Worker exited unexpectedly (status {process.returncode}); staged files are retained for retry'
            status = 'cancelled' if cancelled else 'interrupted' if self.stopping else 'failed' if process.returncode or error else 'completed'
            if status == 'completed' and staging:
                try:
                    Path(staging).rmdir()
                except OSError:
                    pass
        except Exception as exc:
            status = 'interrupted' if self.stopping else 'failed'
            error = f'Worker could not finish ({type(exc).__name__}); verify destination access and system configuration'
        finally:
            if process:
                await terminate(process)
        if status == 'completed' and row.get('finish_available'):
            # The user explicitly accepts omitting all remaining known items.
            self.store.execute('UPDATE jobs SET skipped=MAX(skipped,MAX(0,total_files-files-previously_downloaded)) WHERE id=? AND total_files IS NOT NULL', (row['id'],))
            status = 'partially_complete'
            error = 'Partially complete; available files were published. Failed files were not downloaded. Partial files remain in In Progress.'
        logging.getLogger('magpie.queue').info('download_finished id=%s status=%s', row['id'], status)
        self.store.execute("UPDATE jobs SET status=?,completed_at=?,error=?,speed=NULL,phase=CASE WHEN finish_available=1 AND ?='partially_complete' THEN 'incomplete' ELSE phase END,download_password=CASE WHEN ? IN ('completed','partially_complete') THEN NULL ELSE download_password END WHERE id=?",
                           (status, now(), error, status, status, row['id']))
