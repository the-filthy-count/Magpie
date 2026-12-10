"""Literal file predicates, with explicit handling for unknown measurements."""
import hashlib
import json
import sqlite3
from app.downloads.probe import measurements,describe,remote_metadata,VIDEO_EXTENSIONS


def is_video(metadata):
    return metadata.get('_ytdl_info_dict') is not None or str(metadata.get('extension','')).lower() in VIDEO_EXTENSIONS


def evaluate(options,metadata,info,unknown=None,defer_unknown=False):
    if not options.get('enabled'):return True
    unknown=options.get('include_unknown',True) if unknown is None else unknown
    checks=[('size',options.get('min_size',0),options.get('max_size',0))]
    if is_video(metadata):checks.append(('duration',options.get('min_duration',0),options.get('max_duration',0)))
    missing=False
    for key,low,high in checks:
        if not low and not high:continue
        value=info.get(key)
        if value is None:missing=True
        elif (low and value<low) or (high and value>high):return False
    if is_video(metadata):
        for key,allowed in [('quality',options.get('qualities',[])),('orientation',options.get('orientations',[]))]:
            if not allowed:continue
            if info.get(key) is None:missing=True
            elif info[key] not in allowed:return False
    return (None if defer_unknown else unknown) if missing else True


def requires_probe(options,metadata,info):
    return bool(options.get('enabled') and is_video(metadata) and (
        ((options.get('min_size') or options.get('max_size')) and info.get('size') is None) or
        ((options.get('min_duration') or options.get('max_duration')) and info.get('duration') is None) or
        ((options.get('qualities') or options.get('orientations')) and (not info.get('width') or not info.get('height')))))


class Inspector:
    def __init__(self,root):
        self.root=root
        self.db=sqlite3.connect(root/'media-metadata.sqlite3')
        self.db.execute('CREATE TABLE IF NOT EXISTS metadata (id TEXT PRIMARY KEY, value TEXT NOT NULL)');self.db.commit()
    def inspect(self,key,url,metadata,session,options,timeout=30):
        key=hashlib.sha256(json.dumps([key,str(metadata.get('size')),str(metadata.get('modTime') or metadata.get('date'))]).encode()).hexdigest()
        info=describe(measurements(metadata))
        cached=self.db.execute('SELECT value FROM metadata WHERE id=?',(key,)).fetchone()
        if cached:
            info.update({k:v for k,v in json.loads(cached[0]).items() if v is not None and info.get(k) is None})
        if requires_probe(options,metadata,info) and options.get('probe_metadata',True):
            session.trust_env=False
            info=remote_metadata(url,{**metadata,**{k:v for k,v in info.items() if v is not None}},session,self.root,timeout)
            if info.get('width') and info.get('height') or info.get('duration') is not None:
                self.db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',(key,json.dumps(info)));self.db.commit()
        return describe(info)
