"""Bounded metadata-only worker; no media downloads or archive mutations."""
import asyncio
import json
import logging
import os
import signal
import sys
from pathlib import Path

MAX_FILES=2000
MAX_OUTPUT=2*1024*1024


async def preview_files(spec, timeout=90):
    from app.downloads.queue import terminate
    env={k:v for k,v in os.environ.items() if k.upper() not in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','PYTHONPATH','PYTHONSTARTUP')}
    env['PYTHONDONTWRITEBYTECODE']='1'
    env['MAGPIE_PARENT_PID']=str(os.getpid())
    process=await asyncio.create_subprocess_exec(sys.executable,'-m','app.downloads.preview',stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,start_new_session=True,env=env)
    try:
        async with asyncio.timeout(timeout):
            process.stdin.write((json.dumps(spec)+'\n').encode());await process.stdin.drain();process.stdin.close()
            raw=bytearray()
            while block:=await process.stdout.read(65536):
                raw.extend(block)
                if len(raw)>MAX_OUTPUT:raise ValueError('Album listing exceeded its size limit; use Download all or a smaller album')
            await process.wait()
            result=json.loads(raw)
            if process.returncode or 'error' in result:raise ValueError(result.get('error','Unable to list this album'))
            return result
    except TimeoutError:
        raise ValueError('Album listing timed out. Try again or download all files without selection') from None
    finally:
        await terminate(process)


def run(spec):
    from gallery_dl import config,job,extractor
    from app.core.security import guard_network,landlock,validate_url
    from app.downloads.paths import install_path_boundary
    from app.downloads.selection import file_identity,file_description,file_available
    from app.downloads.options import gallery_name
    root=Path(spec['root']).resolve(strict=True)
    config.clear()
    prefs=spec.get('settings',{})
    config.set((), 'extractor',{'base-directory':str(root),'retries':0,'timeout':min(prefs.get('timeout',30),30),'proxy':None,'proxy-env':False,'password':spec.get('password'),'cookies':spec.get('cookie'),'archive':None})
    config.set(('cache',),'file',str(root/'cache.sqlite3'))
    logging.disable(logging.CRITICAL)
    install_path_boundary(root,False,0);guard_network();landlock([root]);validate_url(spec['url'])
    from app.downloads.bunkr import install_bunkr_support
    install_bunkr_support()
    from app.downloads.routing import route_url
    route=route_url(spec['url'])
    if route['engine']=='yt-dlp':
        # The installed yt-dlp adapter extracts metadata, never downloads media.
        from app.downloads.video import install_video_support
        from app.database.store import DEFAULTS
        install_video_support(root,{**DEFAULTS,**prefs},object(),spec.get('password'))
        config.set(('extractor','ytdl'),'module','yt_dlp')
        url='ytdl:'+spec['url']
    else:url=route.get('extractor_url',spec['url'])
    from gallery_dl.extractor.filester import FilesterFolderExtractor
    FilesterFolderExtractor._download_url=lambda self,slug:''
    from gallery_dl.extractor.pixeldrain import PixeldrainExtractor
    PixeldrainExtractor._available=lambda self,file:True
    from app.downloads.filters import Inspector,evaluate
    from app.downloads.probe import measurements,describe
    import time
    filters=prefs.get('file_filters') or {}
    inspector=Inspector(root) if filters.get('enabled') else None
    probe_until=time.monotonic()+8
    files=[];identities=set();visited=set();title=[''];failure=[False]
    class Listing(job.Job):
        def handle_directory(self,metadata):
            if not title[0]:
                album=metadata.get('album') or {}
                title[0]=str(gallery_name(metadata) or album.get('title') or self.extractor.kwdict.get('folder_name') or metadata.get('title') or '')[:500]
        def handle_url(self,url,metadata):
            ident=file_identity(self.extractor.category,url,metadata)
            if ident in identities:raise ValueError('Album contains ambiguous file identities')
            identities.add(ident)
            name,size=file_description(metadata)
            available=file_available(self.extractor.category,metadata)
            info=describe(measurements(metadata))
            if inspector and len(files)<4 and time.monotonic()<probe_until:
                info=inspector.inspect(ident,url,metadata,self.extractor.session,filters,timeout=max(.1,probe_until-time.monotonic()))
            match=evaluate(filters,metadata,info,defer_unknown=True)
            files.append(dict(id=ident,name=name,size=info.get('size') if info.get('size') is not None else size,available=available,width=info.get('width'),height=info.get('height'),duration=info.get('duration'),orientation=info.get('orientation'),quality=info.get('quality'),filter_match=match))
            if len(files)>MAX_FILES:raise ValueError('Album has too many entries for file selection')
        def handle_queue(self,url,metadata):
            if len(self.parents)>=8 or len(visited)>=200:raise ValueError('Album recursion limit reached')
            if url in visited:return
            visited.add(url);validate_url(url)
            cls=metadata.get('_extractor')
            child=cls.from_url(url) if cls else extractor.find(url)
            if not child:failure[0]=True;return
            task=Listing(child,self)
            if task.run():failure[0]=True
    task=Listing(url)
    status=task.run()
    if status or failure[0] or not files or len(files)>MAX_FILES:
        raise ValueError('The engine could not list every file. Check the link/password or download all without selection (maximum 2,000 selectable files)')
    return {'title':title[0],'files':files,'single_file':len(files)==1}


if __name__=='__main__':
    os.umask(0o077)
    import ctypes,resource
    parent=int(os.environ.get('MAGPIE_PARENT_PID',str(os.getppid())))
    if ctypes.CDLL(None).prctl(1,signal.SIGKILL,0,0,0) or os.getppid()!=parent:sys.exit(1)
    resource.setrlimit(resource.RLIMIT_AS,(768*1024*1024,768*1024*1024))
    try:print(json.dumps(run(json.loads(sys.stdin.readline()))),flush=True)
    except Exception:
        print(json.dumps({'error':'Unable to list the complete album. Check the link/password or download all without selection (maximum 2,000 selectable files).'}),flush=True)
        sys.exit(1)
