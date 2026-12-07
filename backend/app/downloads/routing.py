"""Network-free routing using the installed gallery-dl extractor registry."""
import threading
import re
from urllib.parse import urlsplit

_classes = None
_lock = threading.Lock()


def route_url(url):
    global _classes
    # Match classes without instantiating extractors: constructors may access
    # configuration or credentials. The registry is loaded once under a lock.
    with _lock:
        if _classes is None:
            from gallery_dl import extractor
            classes = extractor.extractors()
            _classes = sorted(classes, key=lambda cls: cls.category == 'directlink')
        classes = _classes
    # gallery-dl provides a native bunkr: prefix for mirrors outside its
    # compiled domain list. Keep using its extractors, rather than rewriting
    # URLs to a different host or implementing another downloader.
    candidates=[url]
    host=urlsplit(url).hostname or ''
    if re.fullmatch(r'(?:app\.)?bunkr+\.[a-z]{2,63}',host,re.I):
        if not any(cls.category=='bunkr' and cls.pattern.match(url) for cls in classes):
            candidates.insert(0,'bunkr:'+url)
    for candidate in candidates:
        for cls in classes:
            if not cls.category.startswith('ytdl') and cls.pattern.match(candidate):
                result = {'engine': 'gallery-dl', 'engine_extractor': cls.category}
                if candidate!=url:result['extractor_url']=candidate
                # Verified against the pinned extractors: these yield exactly one
                # media URL. A folder/post extractor can yield several and must not
                # inherit a singleton total merely because its first file started.
                if cls.category == 'directlink' or (cls.category, cls.subcategory) in (('filester', 'file'), ('bunkr', 'media'), ('bunkr', 'direct-link'), ('pixeldrain', 'file')):
                    result['total_files'] = 1
                return result
    # yt-dlp's generic extractor matches any HTTP URL. Its match alone is not
    # proof of support; actual extraction stays in the confined queue worker.
    return {'engine': 'yt-dlp', 'engine_extractor': None}
