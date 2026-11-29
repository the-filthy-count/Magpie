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
