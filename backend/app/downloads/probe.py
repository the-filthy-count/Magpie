"""Bounded HTTP metadata reads; ffprobe only sees local, sandboxed data."""
import json
import math
import os
import signal
import struct
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from app.core.security import validate_url

VIDEO_EXTENSIONS=frozenset('mp4 m4v mov mkv webm avi ts mpeg mpg flv ogv gifv'.split())


def number(value):
    try:
        value=float(value)
        return value if math.isfinite(value) and value>=0 else None
    except (ValueError,TypeError):return None


def measurements(data):
    info=data.get('_ytdl_info_dict') or data
    width=number(info.get('width'));height=number(info.get('height'))
    duration=number(info.get('duration'))
    size=number(data.get('size',info.get('filesize')))
    return dict(width=int(width) if width else None,height=int(height) if height else None,duration=duration,size=int(size) if size is not None else None)


def describe(info):
    width,height=info.get('width'),info.get('height')
    orientation=None;quality=None
    if width and height:
        orientation='landscape' if width>height else 'portrait' if height>width else 'square'
        short=min(width,height)
        quality=next((label for minimum,label in [(4320,'8k'),(2160,'4k'),(1440,'1440p'),(1080,'1080p'),(720,'720p'),(0,'sd')] if short>=minimum))
    return {**info,'orientation':orientation,'quality':quality}


@contextmanager
def deadline(seconds):
    previous=signal.getsignal(signal.SIGALRM)
    def expired(*_):raise TimeoutError('Metadata probe timed out')
    signal.signal(signal.SIGALRM,expired)
    old=signal.setitimer(signal.ITIMER_REAL,max(.01,seconds));started=time.monotonic()
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,previous)
        if old[0]:signal.setitimer(signal.ITIMER_REAL,max(.01,old[0]-(time.monotonic()-started)),old[1])


def local_metadata(path):
    from app.downloads.video import media_tool_directory
    path=Path(path)
    if path.is_symlink() or not path.is_file():return {}
    original=os.environ.get('MAGPIE_MEDIA_ROOT');os.environ['MAGPIE_MEDIA_ROOT']=str(path.parent.resolve())
    try:
        result=subprocess.run([str(media_tool_directory()/'ffprobe'),'-v','fatal','-protocol_whitelist','file,pipe','-select_streams','V:0','-probesize','2097152','-analyzeduration','0','-show_entries','stream=width,height,duration,sample_aspect_ratio:stream_side_data=rotation:format=duration','-of','json',str(path.resolve())],capture_output=True,text=True,timeout=8)
        if len(result.stdout)>65536:return {}
        data=json.loads(result.stdout or '{}');stream=next(iter(data.get('streams',[])),{})
        width=number(stream.get('width'));height=number(stream.get('height'))
        if width and height:
            ratio=stream.get('sample_aspect_ratio','1:1').split(':')
            if len(ratio)==2 and number(ratio[0]) and number(ratio[1]):width=round(width*float(ratio[0])/float(ratio[1]))
            rotation=next((number(s.get('rotation')) if number(s.get('rotation')) is not None else float(s['rotation']) for s in stream.get('side_data_list',[]) if 'rotation' in s),0)
            if round(rotation)%180==90:width,height=height,width
        return dict(width=int(width) if width else None,height=int(height) if height else None,duration=number(stream.get('duration')) or number(data.get('format',{}).get('duration')))
    except (OSError,ValueError,OverflowError,subprocess.TimeoutExpired):return {}
    finally:
        if original is None:os.environ.pop('MAGPIE_MEDIA_ROOT',None)
        else:os.environ['MAGPIE_MEDIA_ROOT']=original


def mp4_dimensions(movie):
    def boxes(data):
        offset=0
        while offset+8<=len(data):
            size,kind=struct.unpack('>I4s',data[offset:offset+8]);header=8
            if size==1:
                if offset+16>len(data):return
                size=struct.unpack('>Q',data[offset+8:offset+16])[0];header=16
            if size<header or offset+size>len(data):return
            yield kind,data[offset+header:offset+size]
            offset+=size
    for kind,body in boxes(movie):
        if kind!=b'moov':continue
        for kind,track in boxes(body):
            if kind!=b'trak':continue
            parts=dict(boxes(track));media=parts.get(b'mdia',b'');handler=dict(boxes(media)).get(b'hdlr',b'')
            header=parts.get(b'tkhd',b'')
            if handler[8:12]!=b'vide' or len(header)<84:continue
            width,height=struct.unpack('>II',header[-8:]);width=round(width/65536);height=round(height/65536)
            matrix=struct.unpack('>9i',header[-44:-8])
            if matrix[0]==matrix[4]==0 and abs(matrix[1])==abs(matrix[3])==65536:width,height=height,width
            if 0<width<=100000 and 0<height<=100000:return {'width':width,'height':height}
    return {}


def remote_metadata(url,metadata,session,root,timeout=30,max_bytes=2097152):
    """Read container headers / MP4 movie boxes, never a complete large payload."""
    info=measurements(metadata);used=0
    extension=str(metadata.get('extension') or '').lower()
    if extension not in VIDEO_EXTENSIONS or not url.startswith(('https://','http://')):return describe(info)
    def read(start,length):
        nonlocal used
        if length<1 or used+length>max_bytes:raise ValueError('Metadata byte limit')
        validate_url(url)
        headers={**(metadata.get('_http_headers') or {}),'Range':f'bytes={start}-{start+length-1}','Accept-Encoding':'identity'}
        with session.get(url,headers=headers,stream=True,timeout=(5,5),proxies={'http':None,'https':None}) as response:
            validate_url(response.url)
            validator=metadata.get('_http_validate')
            if callable(validator) and not validator(response):raise ValueError('Media validation failed')
            if response.status_code not in (200,206):raise ValueError('Metadata HTTP response')
            if response.headers.get('Content-Encoding','identity') not in ('','identity'):raise ValueError('Encoded byte range')
            content_range=response.headers.get('Content-Range','')
            if response.status_code==206 and not content_range.startswith(f'bytes {start}-'):raise ValueError('Invalid byte range')
            if response.status_code==200 and start:raise ValueError('Byte ranges unsupported')
            if info['size'] is None:
                total=number(content_range.rpartition('/')[2]) if content_range else number(response.headers.get('Content-Length'))
                if total is not None:info['size']=int(total)
            data=bytearray()
            for block in response.iter_content(chunk_size=min(16384,length)):
                used+=len(block)
                if used>max_bytes:raise ValueError('Metadata byte limit')
                data.extend(block[:length-len(data)])
                if len(data)>=length:break
            return bytes(data)
    try:
        with deadline(timeout),tempfile.TemporaryDirectory(prefix='probe-',dir=root) as directory:
            first=read(0,min(32768,max_bytes));payload=first;moov=None
            if extension in ('mp4','mov','m4v') and not (info['size'] is not None and len(first)>=info['size']):
                offset=0;ftyp=b'';moov=None
                for _ in range(32):
                    header=first[offset:offset+16] if offset+16<=len(first) else read(offset,16)
                    if len(header)<8:break
                    size,kind=struct.unpack('>I4s',header[:8]);minimum=8
                    if size==1:
                        if len(header)<16:break
                        size=struct.unpack('>Q',header[8:16])[0];minimum=16
                    if size<minimum:break
                    if kind==b'ftyp':ftyp=first[offset:offset+size] if offset+size<=len(first) else read(offset,size)
                    if kind==b'moov':
                        moov=first[offset:offset+size] if offset+size<=len(first) else read(offset,size)
                        break
                    offset+=size
                    if info['size'] is not None and offset>=info['size']:break
                if moov is None:raise ValueError('Movie metadata not within limits')
                payload=ftyp+moov
            path=Path(directory)/('metadata.'+extension);path.write_bytes(payload)
            found=local_metadata(path)
            if moov and not (found.get('width') and found.get('height')):found.update(mp4_dimensions(moov))
            info.update({k:v for k,v in found.items() if v is not None})
    except (OSError,ValueError,TimeoutError):pass
    return {**describe(info),'probe_bytes':used}
