"""Count Filester entries with its native extractor, without media token requests."""


def filester_total(extractor):
    from gallery_dl.extractor.common import Message
    # A separate extractor keeps inventory from consuming the downloader's
    # generator or changing its native filenames (including resumable paths).
    probe = type(extractor)(extractor.match)
    probe._download_url = lambda slug: ''
    try:
        probe.initialize()
        count = 0
        for message in probe.items():
            if message[0] == Message.Directory:
                native = probe.kwdict.get('count')
                if type(native) is int and native > 0:
                    return native
            elif message[0] == Message.Url:
                count += 1
        # Only a completed crawl gives a total. Never expose a partial estimate.
        return count if count > 0 else None
    finally:
        # Reuse cookies obtained by the native password flow. Actual downloads
        # still resolve a fresh signed URL immediately before each transfer.
        if probe.session is not None:
            extractor.session = probe.session
