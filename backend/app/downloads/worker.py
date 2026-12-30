"""One isolated gallery-dl process per job. JSON events only on stdout."""
import json
import logging
import os
import sys
import time
from pathlib import Path
from app.core.security import guard_network, landlock, safe_template, validate_url


def emit(**event):
    print(json.dumps(event), flush=True)


def settings_extract_enabled(spec):
    return bool(spec.get('settings',{}).get('extract_archives'))

def clean_staging(root):
    import shutil
    for child in root.iterdir():
        if child.is_dir() and not child.is_symlink():shutil.rmtree(child)
        else:child.unlink()


def archive_processing(root, archive, spec, live_naming):
    from app.database.store import DEFAULTS
    settings={**DEFAULTS,**spec['settings']}
    if not settings['extract_archives']:return set()
    from app.downloads.extraction import ArchiveError,extract_archives
    if not spec.get('publish_destination'):
        raise ArchiveError('Archive extraction requires In Progress storage')
    candidates={}
    if live_naming:
        originals=dict(live_naming.db.execute('SELECT source,original FROM archive_sources'))
        titles=dict(live_naming.db.execute('SELECT source,title FROM archive_titles'))
        for source,native in live_naming.db.execute('SELECT source,native FROM names'):
            if (root/source).is_file():candidates[source]={'original':originals.get(source),'native':native,'gallery':titles.get(source,'')}
    else:
        for path in root.rglob('*'):
            if path.is_file() and not any(p.startswith('.magpie-') for p in path.relative_to(root).parts):
                relative=str(path.relative_to(root));candidates[relative]={'original':path.name,'native':path.name}
    return extract_archives(root,archive,settings,candidates,emit,allow_new_sources=live_naming is not None)


def publication_mapper(live_naming, extracted):
    from app.downloads.options import custom_filename
    labels=live_naming.latest(freeze=True) if live_naming else {'custom_fields':{},'filename_position':'start'}
    native=live_naming.mapper(labels) if live_naming else lambda value:value
    def mapper(relative):
        if relative in extracted:
            return relative.with_name(custom_filename(relative.name,labels['custom_fields'],labels['filename_position']))
        return native(relative)
    return mapper


def run(spec):
    from gallery_dl import config, job, output, exception
    root = Path(spec['destination_path']).resolve(strict=True)
    archive = Path(spec['archive']).resolve(strict=True)
    publish_destination = Path(spec['publish_destination']).resolve(strict=True) if spec.get('publish_destination') else None
    if publish_destination:
        from app.downloads.staging import merge_archive
        merge_archive(Path(spec['published_archive']) / 'archive.sqlite3', archive / 'archive.sqlite3')
    from app.downloads.extraction import ArchiveError,already_published,mark_published
    if spec.get('finish_available'):
        if not publish_destination:
            raise ValueError('In Progress storage is required')
        from app.downloads.staging import publish_files
        from app.downloads.naming import LiveNaming
        naming = LiveNaming(root, archive, spec)
        landlock([root, archive, publish_destination, Path(spec['published_archive'])])
        try:
            if settings_extract_enabled(spec) and already_published(archive,publish_destination,emit):
                return 0
            extracted=archive_processing(root,archive,spec,naming)
        except ArchiveError as exc:
            emit(error=str(exc));return 1
        emit(phase='publishing', speed=None)
        mapper = publication_mapper(naming,extracted)
        published = publish_files(root, publish_destination, spec['job_id'], mapper=mapper, available_only=True)
        if not published and not spec.get('previously_skipped'):
            emit(error='No completed files are available in In Progress; nothing was published.')
            return 1
        merge_archive(archive / 'archive.sqlite3', Path(spec['published_archive']) / 'archive.sqlite3')
        if settings_extract_enabled(spec):mark_published(archive,publish_destination,mapper)
        # Remove only successfully published sources after the archive commits.
        # Unfinished downloads remain untouched for manual recovery.
        from app.downloads.staging import remove_published_sources
        remove_published_sources(root, published)
        return 0
    # No user/system config, hooks, executable expressions or external network
    # downloaders are accepted. Only sandboxed local FFmpeg helpers may execute.
    config.clear()
    from app.database.store import DEFAULTS
    settings = {**DEFAULTS, **spec['settings']}
    from app.downloads.options import accepts_file, gallery_name, install_gallery_prefix
    extractor = {
        'base-directory': str(root), 'archive': str(archive / 'archive.sqlite3'),
        'archive-event': ['file'], 'retries': settings['retries'],
        'timeout': settings['timeout'], 'proxy': None, 'proxy-env': False,
        'path-restrict': 'auto', 'path-remove': '\u0000',
        'cookies-update': False, **settings['advanced'],
    }
    if spec.get('password') is not None:
        extractor['password'] = spec['password']
    if settings['filename']:
        extractor['filename'] = safe_template(settings['filename'])
    if settings['organisation'] in ('flat','flat_gallery'):
        extractor['directory'] = []
    elif settings['organisation'] == 'custom':
        extractor['directory'] = [safe_template(x) for x in settings['directory']]
    if settings['organisation']=='flat_gallery':
        install_gallery_prefix()
    from app.downloads.options import install_custom_fields
    live_naming = None
    if spec.get('naming_control'):
        from app.downloads.naming import LiveNaming
        live_naming = LiveNaming(root, archive, spec)
        live_naming.install()
    else:
        install_custom_fields(spec.get('custom_fields', {}), spec.get('filename_position', 'start'))
    # Organised mode uses the extractor's native metadata-aware layout.
    # Native layouts avoid imposing absent creator/gallery metadata globally.
    if spec.get('cookie'):
        extractor['cookies'] = spec['cookie']
    config.set((), 'extractor', extractor)
    config.set((), 'downloader', {'http': {'rate': settings['rate_limit'] or None, 'progress': 0.5, 'part': True, 'filesize-max': settings['max_file_size'] or None},
                                'ytdl': {'enabled': True, 'module': 'yt_dlp', 'progress': 0.5}})
    config.set(('cache',), 'file', str(archive / 'cache.sqlite3'))
    # Preserve native availability decisions while reporting safe reasons rather
    # than forwarding filenames, URLs or arbitrary remote error messages.
    from collections import Counter
    from gallery_dl.extractor.pixeldrain import PixeldrainExtractor
    selected=set(spec.get('selected_files') or [])
    unavailable = Counter()
    native_available = PixeldrainExtractor._available
    def available(self, metadata):
        if selected:return True  # Defer availability to the selected, fully identified entries.
        result = native_available(self, metadata)
        if not result:
            unavailable[str(metadata.get('availability') or 'unavailable')] += 1
        return result
    PixeldrainExtractor._available = available
    completed_bytes = 0
    current_bytes = 0
    files = skipped = previously_downloaded = filtered_files = 0
    last = 0.0
    class Events(output.NullOutput):
        def phase(self, value):
            emit(phase=value, speed=None)
        def start(self, path):
            nonlocal current_bytes
            current_bytes = 0
            emit(phase='downloading', current_filename=Path(path).name, file_bytes=0, file_total=None, speed=None)
        def progress(self, total, downloaded, speed):
            nonlocal last, current_bytes
            if settings['max_file_size'] and (downloaded > settings['max_file_size'] or (total and total > settings['max_file_size'])):
                raise exception.StopDownload()
            current_bytes = downloaded
            now = time.monotonic()
            if now - last >= .5:
                last = now
                emit(phase='downloading', bytes=completed_bytes + downloaded, file_bytes=downloaded, file_total=total, speed=speed)
        def success(self, path):
            nonlocal completed_bytes, files, current_bytes
            # File size after finalization is authoritative, including resume.
            completed_bytes += Path(path).stat().st_size
            current_bytes = 0
            files += 1
            emit(phase='downloading', files=files, bytes=completed_bytes, current_filename=Path(path).name,
                 file_bytes=None, file_total=None, speed=None)
        def skip(self, path):
            nonlocal previously_downloaded
            previously_downloaded += 1
            emit(previously_downloaded=previously_downloaded)
    events = Events()
    from app.downloads.video import install_video_support
    install_video_support(root, settings, events, spec.get('password'))
    config.set(('extractor', 'ytdl'), 'module', 'yt_dlp')
    output.select = lambda: events
    class SanitizedLog(logging.Handler):
        def emit(self, record):
            # Do not forward extractor messages: URLs/tokens/cookies may be embedded.
            if record.levelno >= logging.WARNING:
                emit(message=f'{record.name.split(".")[0]}: {record.levelname.lower()}; see job outcome')
    logging.basicConfig(handlers=[SanitizedLog()], level=logging.WARNING, force=True)
    from app.downloads.paths import install_path_boundary
    install_path_boundary(root, settings['organisation'] == 'organised', settings['max_file_size'])
    guard_network()
    landlock([root, archive] + ([publish_destination, Path(spec['published_archive'])] if publish_destination else []))
    if settings['extract_archives']:
        try:
            if already_published(archive,publish_destination,emit):
                clean_staging(root);return 0
        except ArchiveError as exc:
            emit(error=str(exc));return 1
    validate_url(spec['url'])
    from app.downloads.filters import Inspector,evaluate,requires_probe,is_video
    from app.downloads.probe import local_metadata,describe,measurements
    from app.downloads.selection import file_identity
    filters=settings.get('file_filters') or {}
    inspector=Inspector(archive) if filters.get('enabled') else None
    class FilteredFile(Exception):pass
    from app.downloads.staging import remove_published_sources
    check_completed=filters.get('enabled') and (filters.get('verify_after_download') or filters.get('min_size') or filters.get('max_size'))
    if check_completed:
        from gallery_dl.path import PathFormat
        native_finalize=PathFormat.finalize
        def checked_finalize(pathfmt,*args,**kwargs):
            source=Path(pathfmt.temppath or pathfmt.realpath)
            if source.is_file():
                if source.is_symlink() or not source.resolve().is_relative_to(root):raise PermissionError('Invalid inspection path')
                known=pathfmt.kwdict.get('_magpie_filter_info') or measurements(pathfmt.kwdict)
                completed_policy=filters
                if filters.get('verify_after_download'):
                    if is_video(pathfmt.kwdict):known.update({k:v for k,v in local_metadata(source).items() if v is not None})
                else:completed_policy={**filters,'min_duration':0,'max_duration':0,'qualities':[],'orientations':[]}
                info=describe({**known,'size':source.stat().st_size})
                if not evaluate(completed_policy,pathfmt.kwdict,info):
                    remove_published_sources(root,[source.relative_to(root)])
                    raise FilteredFile()
            return native_finalize(pathfmt,*args,**kwargs)
        PathFormat.finalize=checked_finalize
    selected_seen=set()
    if selected:emit(total_files=len(selected))
    videos_seen = 0
    filester_count = None
    class AlbumDownloadJob(job.DownloadJob):
        def handle_url(self, url, metadata):
            nonlocal videos_seen, skipped, filtered_files, completed_bytes, current_bytes
            if selected:
                from app.downloads.selection import file_available
                key=file_identity(self.extractor.category,url,metadata)
                if key not in selected:return
                if key in selected_seen:return
                selected_seen.add(key)
                if not file_available(self.extractor.category,metadata):
                    unavailable[str(metadata['availability'])]+=1
                    self.status|=1
                    return
            if settings['max_files'] and files >= settings['max_files']:
                raise exception.StopExtraction()
            if metadata.get('_ytdl_info_dict') is not None:
                if settings['playlist']=='single' and videos_seen:
                    raise exception.StopExtraction()
                videos_seen += 1
            if not accepts_file(settings, metadata):
                skipped += 1
                emit(skipped=skipped)
                return
            info=describe(measurements(metadata))
            if inspector:
                if requires_probe(filters,metadata,info):emit(phase='inspecting',speed=None)
                info=inspector.inspect(file_identity(self.extractor.category,url,metadata),url,metadata,self.extractor.session,filters)
                emit(phase='downloading',speed=None)
                accepted=evaluate(filters,metadata,info,defer_unknown=filters.get('verify_after_download',False))
                if accepted is False:
                    skipped+=1;filtered_files+=1
                    emit(skipped=skipped,filtered_files=filtered_files,file_bytes=None,file_total=None,speed=None)
                    return
            title=gallery_name(metadata) or getattr(self,'_magpie_gallery','')
            if title:metadata['_magpie_gallery']=title
            metadata['_magpie_filter_info']=info
            before={str(p) for p in root.rglob('*') if p.is_file()} if check_completed else set()
            try:return super().handle_url(url, metadata)
            except FilteredFile:
                for path in root.rglob('*'):
                    if str(path) not in before and path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root):remove_published_sources(root,[path.relative_to(root)])
                skipped+=1;filtered_files+=1;completed_bytes+=current_bytes;current_bytes=0
                emit(phase='downloading',skipped=skipped,filtered_files=filtered_files,bytes=completed_bytes,file_bytes=None,file_total=None,speed=None,current_filename=None)
                return

        def handle_directory(self, metadata):
            if self.extractor.category == 'filester' and self.extractor.subcategory == 'folder':
                # The pinned extractor stores folder metadata in kwdict and
                # emits an empty Directory payload, rather than count in metadata.
                count = self.extractor.kwdict.get('count')
                if type(count) is int and count > 0 and filester_count is None:
                    emit(total_files=len(selected) if selected else count)
            if self.extractor.category == 'pixeldrain':
                if self.extractor.subcategory == 'album':
                    count = 1 if self.extractor.file_index is not None else metadata.get('album', {}).get('count')
                    if type(count) is int and count > 0:
                        emit(total_files=len(selected) if selected else count)
                elif self.extractor.subcategory == 'file' and metadata.get('availability'):
                    unavailable[str(metadata['availability'])] += 1
            self._magpie_gallery=gallery_name(metadata)
            if not self._magpie_gallery and self.extractor.subcategory in ('album','gallery'):
                title=metadata.get('title')
                if isinstance(title,str) and title.strip().lower() not in ('none','unknown','null'):
                    self._magpie_gallery=title.strip()
            # In the pinned Bunkr album extractor, Directory.count is the
            # album total. Other extractors may use count for individual posts.
            if self.extractor.category == 'bunkr' and self.extractor.subcategory in ('album','media','direct-link'):
                count = metadata.get('count')
                if type(count) is int and count > 0:
                    emit(total_files=len(selected) if selected else count)
            return super().handle_directory(metadata)
    from app.downloads.bunkr import install_bunkr_support
    install_bunkr_support()
    from app.downloads.routing import route_url
    routing = route_url(spec['url'])
    engine = routing['engine']
    if engine == 'gallery-dl':
        try:
            task = AlbumDownloadJob(routing.get('extractor_url',spec['url']))
        except exception.NoExtractorError:
            engine = 'yt-dlp'
            task = AlbumDownloadJob('ytdl:' + spec['url'])
    else:
        # Internal prefix only; validate_url above still guards the real URL.
        task = AlbumDownloadJob('ytdl:' + spec['url'])
    emit(engine=engine, engine_extractor=getattr(task.extractor, 'ytdl_ie_key', None) if engine == 'yt-dlp' else task.extractor.category)
    if routing.get('total_files') == 1:
        emit(total_files=1)
    if engine == 'gallery-dl' and task.extractor.category == 'filester' and task.extractor.subcategory == 'folder':
        from app.downloads.inventory import filester_total
        emit(phase='counting', speed=None)
        try:
            total = filester_count = filester_total(task.extractor)
        except Exception:
            total = None
            emit(message='Album total could not be determined; continuing without an estimate')
        if total:
            emit(total_files=len(selected) if selected else total)
        emit(phase='downloading', speed=None)
    task.run()
    if task.status:
        if unavailable:
            blocked = unavailable.get('file_rate_limited_captcha_required', 0)
            message = (f'Pixeldrain requires a CAPTCHA for {blocked} file(s). ' if blocked else '')
            message += f'Pixeldrain reports {sum(unavailable.values())} unavailable file(s); the album is incomplete. '
            if publish_destination:
                message += 'Completed files remain in In Progress. '
            message += 'Retry after the site restriction clears; archived completed files will be skipped.'
            emit(error=message)
        elif engine == 'yt-dlp':
            emit(error='yt-dlp could not download media from this URL. The page may be unsupported or require a link password or cookies; check site availability and authentication.')
        else:
            emit(error=f'gallery-dl exited with status {task.status}. Check site support, link passwords, cookies, rate limits and destination permissions.')
    if not task.status and live_naming and not publish_destination:
        live_naming.finish_pending()
        if live_naming.last_source:
            emit(current_filename=live_naming.last_source.name)
    if selected and selected_seen!=selected:
        emit(error='Some selected files are missing or unavailable. The album may have changed; retained files can be recovered or retried.');return 1
    extracted=set()
    if not task.status:
        try:
            extracted=archive_processing(root,archive,spec,live_naming)
        except ArchiveError as exc:
            emit(error=str(exc));return 1
    if not task.status and publish_destination:
        emit(phase='publishing', speed=None)
        from app.downloads.staging import publish_files, merge_archive
        try:
            mapper = publication_mapper(live_naming,extracted)
            publish_files(root, publish_destination, spec['job_id'], mapper=mapper)
        except FileExistsError:
            emit(error='Publication found a conflicting destination filename. Existing files were not overwritten; staged files are retained for retry.')
            return 1
        merge_archive(archive / 'archive.sqlite3', Path(spec['published_archive']) / 'archive.sqlite3')
        if settings['extract_archives']:mark_published(archive,publish_destination,mapper)
        last_file=sorted(extracted)[-1] if extracted else live_naming.last_source if live_naming else None
        if last_file is not None:
            emit(current_filename=mapper(last_file).name)
        # Sources are retained until every file is published and the shared archive commits.
        clean_staging(root)
    return task.status


if __name__ == '__main__':
    os.umask(0o077)
    # A killed scheduler must not leave an orphaned downloader behind.
    import ctypes
    import signal
    parent = int(os.environ.get('MAGPIE_PARENT_PID', str(os.getppid())))
    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
        sys.exit(1)
    try:
        sys.exit(run(json.loads(sys.stdin.readline())))
    except Exception as exc:
        # Errors are classified without emitting arbitrary exception payloads.
        if isinstance(exc, RuntimeError) and str(exc).startswith('Linux Landlock'):
            emit(error=str(exc))
        else:
            emit(error=f'Download stopped ({type(exc).__name__}). Check the URL, authentication and filesystem permissions.')
        sys.exit(1)
