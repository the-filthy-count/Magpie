"""Real pinned Filester folder extractor, controlled HTTP, no website access."""
import json
import subprocess
import sys
from app.database.store import DEFAULTS
from test_engine import SCRIPT,PNG


def test_real_filester_folder_count_reaches_progress(tmp_path):
    root=tmp_path/'media';root.mkdir();archive=tmp_path/'archive';archive.mkdir()
    html='''<meta property="og:title" content="Fixture album"><a href="/t/folder">
<span>Created Nov 01, 2026</span><span>2 files</span><span>1 MB</span>
'''
    for name in ('first','second'):
        html+=f'''<div class="file-item" data-name="{name}.png" data-size="1 MB" data-date="2026-11-01T12:00:00Z"><a href='/d/{name}'><img src="/t/{name}"></button>'''
    code=SCRIPT.replace('def send(self,request,**kwargs):','''
import socket
socket.getaddrinfo=lambda host,port,*a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',port))]
html=spec.pop('folder_html').encode()
def send(self,request,**kwargs):
    global payload
    if '/f/' in request.url:
        body=html
    elif '/v2/api/public/download' in request.url:
        slug=json.loads(request.body)['file_slug']
        body=json.dumps(dict(server='https://93.184.216.34',file=slug+'.png',token='fixture')).encode()
    else:
        body=payload
''').replace("str(len(payload))","str(len(body))").replace('io.BytesIO(payload)','io.BytesIO(body)')
    spec=dict(url='https://filester.me/f/FIXTURE',destination_path=str(root),archive=str(archive),settings={**DEFAULTS,'organisation':'flat','retries':0},payload=PNG.hex(),folder_html=html)
    for attempt in range(2):
        result=subprocess.run([sys.executable,'-c',code],input=json.dumps(spec)+'\n',capture_output=True,text=True,timeout=20)
        assert result.returncode==0,result.stdout+result.stderr
        events=[json.loads(line) for line in result.stdout.splitlines()]
        assert [e['total_files'] for e in events if 'total_files' in e]==[2]
        assert any(e.get('files' if attempt==0 else 'previously_downloaded')==2 for e in events)
    assert len(list(root.glob('*.png')))==2


def test_zero_native_count_falls_back_to_full_native_inventory(tmp_path):
    root=tmp_path/'media';root.mkdir();archive=tmp_path/'archive';archive.mkdir()
    header='''<meta property="og:title" content="Fixture album"><a href="/t/folder"><span>Created Nov 01, 2026</span><span>0 files</span><span>1 MB</span>'''
    def item(name):return f'''<div class="file-item" data-name="{name}.png" data-size="1 MB" data-date="2026-11-01T12:00:00Z"><a href='/d/{name}'><img src="/t/{name}"></button>'''
    pages=[header+item('one')+item('two')+'>→</a>',header+item('three')]
    code=SCRIPT.replace('def send(self,request,**kwargs):','''
import socket
from urllib.parse import urlsplit,parse_qs
socket.getaddrinfo=lambda host,port,*a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',port))]
pages=spec.pop('pages');token_requests=0;folder_requests=0
native_run=run
def run(spec):
    result=native_run(spec)
    print(json.dumps(dict(token_requests=token_requests,folder_requests=folder_requests)),flush=True)
    return result
def send(self,request,**kwargs):
    global token_requests,folder_requests
    if '/f/' in request.url:
        folder_requests+=1
        number=int(parse_qs(urlsplit(request.url).query).get('page',['1'])[0])
        body=pages[number-1].encode()
    elif '/v2/api/public/download' in request.url:
        # Counting must finish before the first expiring media token is requested.
        assert folder_requests>=3
        token_requests+=1
        slug=json.loads(request.body)['file_slug']
        body=json.dumps(dict(server='https://93.184.216.34',file=slug+'.png',token='fixture')).encode()
    else:body=payload
''').replace('str(len(payload))','str(len(body))').replace('io.BytesIO(payload)','io.BytesIO(body)')
    spec=dict(url='https://filester.me/f/FIXTURE',destination_path=str(root),archive=str(archive),settings={**DEFAULTS,'organisation':'flat','retries':0},payload=PNG.hex(),pages=pages)
    for attempt in range(2):
        result=subprocess.run([sys.executable,'-c',code],input=json.dumps(spec)+'\n',capture_output=True,text=True,timeout=20)
        assert result.returncode==0,result.stdout+result.stderr
        events=[json.loads(line) for line in result.stdout.splitlines()]
        assert [e['total_files'] for e in events if 'total_files' in e]==[3]
        assert events[-1]['token_requests']==3  # no token requests during inventory
        assert events[-1]['folder_requests']==4
        from app.core.progress import progress_fields
        state={'files':0,'skipped':0,'previously_downloaded':0}
        partial=[]
        for event in events:
            state.update(event)
            if event.get('files' if attempt==0 else 'previously_downloaded')==1:
                partial.append(progress_fields(state)['album_progress_percent'])
        assert partial==[33.33]
        assert any(e.get('files' if attempt==0 else 'previously_downloaded')==3 for e in events)
    assert len(list(root.glob('*.png')))==3


def test_incomplete_inventory_never_returns_partial_count():
    import pytest
    from app.downloads.inventory import filester_total
    from gallery_dl.extractor.common import Message
    class Broken:
        session=None
        match=None
        def __init__(self,match):self.kwdict={'count':0}
        def initialize(self):pass
        def items(self):
            yield Message.Directory,'',{}
            yield Message.Url,'',{}
            raise OSError('fixture')
    with pytest.raises(OSError):filester_total(Broken(None))
