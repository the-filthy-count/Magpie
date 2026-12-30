"""Follow Bunkr's published signing-service location using the native extractor."""
import re
from urllib.parse import urlsplit

# Only accept the HTTPS signing hosts published under Bunkr's CDN domain.
_SIGN_URL = re.compile(r'\bvar\s+signUrl\s*=\s*[\"\x27](https://sign-[a-z0-9-]+\.cdn\.cr)/sign[\"\x27]')


def install_bunkr_support():
    from gallery_dl.extractor.bunkr import BunkrAlbumExtractor
    native = BunkrAlbumExtractor.request
    if getattr(native, '_magpie_signer', False):
        return

    def request(self, url, **kwargs):
        response = native(self, url, **kwargs)
        # Read only a successful Bunkr gallery/media HTML page, never an API or
        # signing response. The existing network guard still checks every request.
        page = urlsplit(response.url)
        root = urlsplit(self.root)
        if response.status_code == 200 and page.scheme == 'https' and page.netloc == root.netloc and re.match(r'^/[afvid]/', page.path):
            match = _SIGN_URL.search(response.text)
            if match:
                self.root_sign = match[1]
        return response

    request._magpie_signer = True
    BunkrAlbumExtractor.request = request
