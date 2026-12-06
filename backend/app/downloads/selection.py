"""Stable, literal identities shared by metadata previews and download workers."""
import hashlib
import json
from urllib.parse import urlsplit


def file_identity(category, url, metadata):
    identity={key:str(metadata[key]) for key in ('id','uuid','num','filename','extension') if metadata.get(key) is not None}
    if not identity.get('id') and not identity.get('uuid'):
        parsed=urlsplit(url)
        identity['source']=parsed.hostname or ''
        identity['path']=parsed.path
    return hashlib.sha256(json.dumps([category,identity],sort_keys=True).encode()).hexdigest()


def file_description(metadata):
    name=metadata.get('name') or metadata.get('filename') or metadata.get('title') or 'Unnamed file'
    name=str(name)[:500]
    extension=str(metadata.get('extension') or '')[:20]
    if extension and not name.lower().endswith('.'+extension.lower()):name+='.'+extension
    size=metadata.get('size') or metadata.get('filesize')
    return name, size if type(size) is int and size>=0 else None


def file_available(category, metadata):
    """yt-dlp's availability is a visibility label; Pixeldrain's is an error."""
    value=metadata.get('availability')
    if category.startswith('ytdl') or metadata.get('_ytdl_info_dict') is not None:
        return value in (None,'public','unlisted')
    return not bool(value)
