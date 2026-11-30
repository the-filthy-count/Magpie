"""Bounded, non-overwriting archive extraction in the isolated job worker."""
import ctypes as C
import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path, PurePosixPath
from app.downloads.staging import publish_files, _directory


class ArchiveError(Exception):
    pass


class Reader:
    """Small libarchive read-only adapter. Extraction writes are Python-owned."""
    def __init__(self, fds):
        try:
            self.lib = C.CDLL('libarchive.so.13')
        except OSError:
            raise ArchiveError('Archive support is unavailable in this image') from None
        signatures = {
            'archive_read_new': (C.c_void_p, []),
            'archive_read_open_filenames': (C.c_int, [C.c_void_p,C.POINTER(C.c_char_p),C.c_size_t]),
            'archive_read_next_header': (C.c_int,[C.c_void_p,C.POINTER(C.c_void_p)]),
            'archive_read_data': (C.c_ssize_t,[C.c_void_p,C.c_void_p,C.c_size_t]),
            'archive_read_free': (C.c_int,[C.c_void_p]),
            'archive_entry_pathname_utf8': (C.c_char_p,[C.c_void_p]),
            'archive_entry_filetype': (C.c_uint,[C.c_void_p]),
            'archive_entry_size': (C.c_int64,[C.c_void_p]),
            'archive_entry_size_is_set': (C.c_int,[C.c_void_p]),
            'archive_entry_symlink': (C.c_char_p,[C.c_void_p]),
            'archive_entry_hardlink': (C.c_char_p,[C.c_void_p]),
            'archive_entry_is_encrypted': (C.c_int,[C.c_void_p]),
        }
        for name,(result,args) in signatures.items():
            fn=getattr(self.lib,name);fn.restype=result;fn.argtypes=args
        self.handle=self.lib.archive_read_new()
        if not self.handle:raise ArchiveError('Could not initialise archive reader')
        try:
            for name in ('zip','7zip','rar','rar5','tar'):
                fn=getattr(self.lib,'archive_read_support_format_'+name);fn.argtypes=[C.c_void_p];fn.restype=C.c_int
                if fn(self.handle)<0:raise ArchiveError('Archive format support is unavailable')
            # Only built-in filters: never spawn an external decompressor.
            for name in ('gzip','bzip2','xz','zstd'):
                fn=getattr(self.lib,'archive_read_support_filter_'+name);fn.argtypes=[C.c_void_p];fn.restype=C.c_int
                if fn(self.handle)<0:raise ArchiveError('Archive compression support is unavailable')
            self.paths=(C.c_char_p*(len(fds)+1))(*(os.fsencode('/proc/self/fd/'+str(fd)) for fd in fds),None)
            if self.lib.archive_read_open_filenames(self.handle,self.paths,65536)!=0:
                raise ArchiveError('Archive is corrupt, encrypted or unsupported; originals were kept')
        except BaseException:
            self.close();raise
    def close(self):
        if self.handle:self.lib.archive_read_free(self.handle);self.handle=None
    def entries(self):
        entry=C.c_void_p()
        while True:
            code=self.lib.archive_read_next_header(self.handle,C.byref(entry))
            if code==1:return
            if code!=0:raise ArchiveError('Archive is incomplete, corrupt, encrypted or unsupported; originals were kept')
            lib=self.lib
            if lib.archive_entry_symlink(entry) is not None or lib.archive_entry_hardlink(entry) is not None:
                raise ArchiveError('Archive links are not allowed; originals were kept')
            if lib.archive_entry_is_encrypted(entry)>0:
                raise ArchiveError('Encrypted archives are not supported; originals were kept')
            raw=lib.archive_entry_pathname_utf8(entry)
            if not raw:raise ArchiveError('Archive has an invalid filename; originals were kept')
            try:name=raw.decode('utf-8')
            except UnicodeDecodeError:raise ArchiveError('Archive filename encoding is unsupported') from None
            yield name,lib.archive_entry_filetype(entry),lib.archive_entry_size(entry) if lib.archive_entry_size_is_set(entry) else None
    def chunks(self):
        buffer=C.create_string_buffer(1024*1024)
        while True:
            size=self.lib.archive_read_data(self.handle,buffer,len(buffer))
            if size<0:raise ArchiveError('Archive data failed validation; originals were kept')
            if size==0:return
            yield buffer.raw[:size]


def safe_relative(value):
    name=value.replace('\\','/')
    parts=name.split('/')
    if name.startswith('/') or re.match(r'^[A-Za-z]:',name) or '..' in parts or '\x00' in name:
        raise ArchiveError('Archive path escapes its output directory; originals were kept')
    path=PurePosixPath(name)
    if len(path.parts)>32 or len(name)>4096 or any(p.startswith('.magpie-') for p in path.parts):
        raise ArchiveError('Archive contains an unsafe or excessive directory structure')
    if path.name.endswith(('.part','.ytdl')):
        raise ArchiveError('Archive contains reserved temporary filenames')
    return Path(*path.parts)


def open_source(root, relative):
    relative=safe_relative(str(relative))
    parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in relative.parts[:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
            os.close(parent);parent=child
        fd=os.open(relative.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd);raise ArchiveError('Only regular archive files can be read')
        return fd
    finally:os.close(parent)


def fingerprint(root, relative):
    fd=open_source(root,relative)
    try:
        item=os.fstat(fd);return [item.st_ino,item.st_size,item.st_mtime_ns]
    finally:os.close(fd)


def groups(candidates):
    """Group by original metadata names, not extractor IDs or user tag prefixes."""
    grouped={}
    for source,info in candidates.items():
        path=safe_relative(source);name=info.get('original') or path.name
        match=re.fullmatch(r'(.+)\.part(\d+)\.rar',name,re.I)
        split=re.fullmatch(r'(.+\.(?:7z|zip))\.(\d{3})',name,re.I)
        old=re.fullmatch(r'(.+)\.r(\d{2,3})',name,re.I)
        if match:family=match[1]+'.rar';index=int(match[2]);kind='part';first=1
        elif split:family=split[1];index=int(split[2]);kind='split';first=1
        elif old:family=old[1]+'.rar';index=int(old[2])+1;kind='old';first=0
        elif name.lower().endswith('.rar'):family=name;index=0;kind='old';first=0
        elif name.lower().endswith(('.zip','.7z','.tar','.tar.gz','.tgz','.tar.bz2','.tbz2','.tar.xz','.txz','.tar.zst')):
            family=source;index=0;kind='single';first=0
        else:continue
        key=(str(path.parent),family.casefold(),kind)
        group=grouped.setdefault(key,{'parts':{},'first':first})
        if index in group['parts']:raise ArchiveError('Ambiguous archive volumes; originals were kept')
        group['parts'][index]=(source,info)
    result=[]
    for group in grouped.values():
        indices=sorted(group['parts'])
        if indices!=list(range(group['first'],indices[-1]+1)):
            raise ArchiveError('Archive volumes are missing; originals were kept')
        result.append([group['parts'][i] for i in indices])
    return result


def save_state(path,state):
    temporary=path.with_suffix('.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as stream:
        json.dump(state,stream);stream.flush();os.fsync(stream.fileno())
    temporary.replace(path)
    parent=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(parent)
    finally:os.close(parent)


def extract_archives(root, state_dir, options, candidates, notify=lambda **_:None, allow_new_sources=False):
    root=Path(root);state_dir=Path(state_dir);state_path=state_dir/'extraction.json'
    state=json.loads(state_path.read_text()) if state_path.exists() else {'groups':{}}
    if 'candidates' not in state:
        state['candidates']=candidates
    elif allow_new_sources:
        state['candidates'].update(candidates)
    candidates=state['candidates']
    mode=state.setdefault('organisation',options.get('organisation','organised'))
    save_state(state_path,state)
    total_bytes=total_files=total_entries=0;outputs=[]
    # Retried jobs keep their successfully extracted payloads, even after sources
    # were intentionally removed. Missing payloads must never look successful.
    for record in state['groups'].values():
        total_entries+=record.get('entries',len(record['outputs']))
        for relative,size in record['outputs'].items():
            fd=open_source(root,relative)
            try:
                if os.fstat(fd).st_size!=size:raise ArchiveError('Extracted files changed or are missing; retry needs the original archive')
            finally:os.close(fd)
            outputs.append(relative);total_bytes+=size;total_files+=1
    max_bytes=options['archive_max_bytes'];max_files=options['archive_max_files']
    if total_bytes>max_bytes or total_entries>max_files:raise ArchiveError('Extracted data exceeds the configured limits')
    notify(phase='extracting',speed=None,extracted_files=total_files,extracted_bytes=total_bytes)
    for group in groups(candidates):
        sources=[item[0] for item in group]
        key=hashlib.sha256('\x00'.join(sources).encode()).hexdigest()
        if key in state['groups']:continue
        fds=[];work=root/('.magpie-extract-'+key)
        try:
            original={source:fingerprint(root,source) for source in sources}
            for source in sources:fds.append(open_source(root,source))
            if work.is_symlink():raise ArchiveError('Unsafe extraction workspace')
            if work.exists():shutil.rmtree(work)
            work.mkdir(mode=0o700)
            payload=work/'payload';payload.mkdir(mode=0o700)
            reader=Reader(fds);seen=set();inventory={};entries=used=0
            workspace=os.open(payload,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                for name,kind,expected in reader.entries():
                    entries+=1
                    if total_entries+entries>max_files:raise ArchiveError('Archive entry-count limit exceeded; originals were kept')
                    relative=safe_relative(name)
                    if not relative.parts:
                        if kind==stat.S_IFDIR:continue
                        raise ArchiveError('Archive has an empty file name')
                    if kind==stat.S_IFDIR:
                        fd=_directory(workspace,relative.parts);os.close(fd);continue
                    if kind!=stat.S_IFREG:raise ArchiveError('Archive special files are not allowed')
                    if str(relative) in seen:raise ArchiveError('Archive contains duplicate file paths')
                    seen.add(str(relative))
                    if total_files+len(inventory)+1>max_files:raise ArchiveError('Archive file-count limit exceeded; originals were kept')
                    if expected is not None and (expected<0 or total_bytes+used+expected>max_bytes):raise ArchiveError('Archive size limit exceeded; originals were kept')
                    parent=_directory(workspace,relative.parts[:-1]);size=0
                    try:
                        fd=os.open(relative.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=parent)
                        with os.fdopen(fd,'wb') as stream:
                            for block in reader.chunks():
                                if total_bytes+used+size+len(block)>max_bytes:raise ArchiveError('Archive size limit exceeded; originals were kept')
                                if size==0 or size//16777216!=(size+len(block))//16777216:
                                    if shutil.disk_usage(root).free<len(block)+256*1024*1024:raise ArchiveError('Insufficient free space for archive extraction; originals were kept')
                                stream.write(block);size+=len(block)
                            stream.flush();os.fsync(stream.fileno())
                    finally:os.close(parent)
                    if expected is not None and size!=expected:raise ArchiveError('Archive is incomplete; originals were kept')
                    inventory[str(relative)]=size;used+=size
            finally:
                reader.close();os.close(workspace)
            if not inventory:raise ArchiveError('Archive contains no usable files; originals were kept')
            # A folder per archive avoids overwriting similarly named payloads.
            native=group[0][1].get('native') or Path(sources[0]).name
            stem=re.sub(r'(?:\.part\d+\.rar|\.(?:7z|zip)\.\d{3}|\.tar\.(?:gz|bz2|xz|zst)|\.[^.]+)$','',native,flags=re.I)
            folder=safe_relative(str(Path(sources[0]).parent/(stem or ('archive-'+key[:12]))))
            publish_area=work/'publish';publish_area.mkdir(mode=0o700)
            mapped={}
            if mode in ('flat','flat_gallery'):
                from app.downloads.options import custom_filename
                title=group[0][1].get('gallery','')
                for relative,size in inventory.items():
                    name=Path(relative).name
                    if mode=='flat_gallery' and title:
                        name=custom_filename(name,{'gallery':title[:100]},'start')
                    target=str(safe_relative(name))
                    if target in mapped or target in outputs or target in candidates:
                        raise ArchiveError('Flattened archive filenames collide; originals were kept. Use organised layout or rename the conflicting files')
                    mapped[target]=(relative,size)
                source_fd=os.open(payload,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                area_fd=os.open(publish_area,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:
                    for target,(relative,size) in mapped.items():
                        relative=Path(relative)
                        parent=_directory(source_fd,relative.parts[:-1])
                        try:os.link(relative.name,target,src_dir_fd=parent,dst_dir_fd=area_fd,follow_symlinks=False)
                        finally:os.close(parent)
                finally:os.close(source_fd);os.close(area_fd)
                output_sizes={target:size for target,(_,size) in mapped.items()}
            else:
                area_fd=os.open(publish_area,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:folder_fd=_directory(area_fd,folder.parts);os.close(folder_fd)
                finally:os.close(area_fd)
                publish_files(payload,publish_area/folder,key)
                output_sizes={str(folder/relative):size for relative,size in inventory.items()}
            publish_files(publish_area,root,key)
            record={'sources':original,'entries':entries,'outputs':output_sizes}
            state['groups'][key]=record;save_state(state_path,state)
            outputs.extend(record['outputs']);total_files+=len(inventory);total_bytes+=used;total_entries+=entries
            notify(extracted_files=total_files,extracted_bytes=total_bytes)
        finally:
            for fd in fds:os.close(fd)
            if work.exists() and not work.is_symlink():shutil.rmtree(work)
    # Cleanup happens only after ALL archive sets have extracted successfully.
    if set(outputs).intersection(source for record in state['groups'].values() for source in record['sources']):
        raise ArchiveError('Extracted files overlap downloaded archives; originals were kept')
    if options['delete_archives']:
        for record in state['groups'].values():
            for source,expected in record['sources'].items():
                try:current=fingerprint(root,source)
                except FileNotFoundError:continue
                if current!=expected:raise ArchiveError('An archive changed after extraction; it was not removed')
                relative=safe_relative(source)
                parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:
                    for part in relative.parts[:-1]:
                        child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent);os.close(parent);parent=child
                    os.unlink(relative.name,dir_fd=parent)
                finally:os.close(parent)
    return {Path(relative) for relative in outputs}


def mark_published(state_dir, destination, mapper):
    path=Path(state_dir)/'extraction.json'
    if not path.exists():return
    state=json.loads(path.read_text())
    files={str(mapper(Path(name))):size for record in state['groups'].values() for name,size in record['outputs'].items()}
    state['published']={'destination':str(destination),'files':files}
    save_state(path,state)


def already_published(state_dir, destination, notify=lambda **_:None):
    path=Path(state_dir)/'extraction.json'
    if not path.exists():return False
    state=json.loads(path.read_text());published=state.get('published')
    if published is None:return False
    if published['destination']!=str(destination):raise ArchiveError('Archive publication destination changed')
    total=0
    for relative,size in published['files'].items():
        fd=open_source(destination,relative)
        try:
            if os.fstat(fd).st_size!=size:raise ArchiveError('Previously published extracted files are missing or changed')
        finally:os.close(fd)
        total+=size
    notify(extracted_files=len(published['files']),extracted_bytes=total,speed=None)
    return True
