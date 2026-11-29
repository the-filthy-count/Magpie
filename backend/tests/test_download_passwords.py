import asyncio
import json
import subprocess
import sys
import pytest
from app.database.store import Store,DEFAULTS
from app.downloads.queue import Queue
from app.models.schemas import DownloadCreate
from test_engine import SCRIPT,PNG
from test_queue import insert

SECRET='  private-link-password-Ω  '


def create(admin,destination,password=SECRET):
    return admin.post('/api/downloads',json={'url':'https://example.com/protected','destination_id':destination['id'],'password':password})


def test_password_is_private_persistent_and_editable(admin,destination):
    response=create(admin,destination);assert response.status_code==201,response.text
    job=response.json();ident=job['id'];assert job['has_password'] is True
    assert SECRET not in response.text and 'download_password' not in job
    store=admin.app_ref.state.store
    assert Store(store.path).one('SELECT download_password FROM jobs WHERE id=?',(ident,))['download_password']==SECRET
    from pathlib import Path
    assert Path(store.path).stat().st_mode&0o777==0o600
    for path in ('/api/downloads','/api/downloads/'+ident,'/api/system'):
        data=admin.get(path);assert 'private-link-password' not in data.text and 'download_password' not in data.text
    token=admin.post('/api/tokens',json={'name':'Password progress'}).json()
    route=next(r.endpoint for r in admin.app_ref.routes if getattr(r,'path',None)=='/api/events')
    class Request:
        async def is_disconnected(self):return False
    async def event():
        result=await route(Request(),{'api_token':token['id']})
        item=await anext(result.body_iterator)
        assert 'private-link-password' not in item and 'download_password' not in item
        assert json.loads(item.split('data: ')[1])['downloads'][0]['has_password'] is True
        await result.body_iterator.aclose()
    asyncio.run(event())
    changed=admin.patch('/api/downloads/'+ident+'/password',json={'password':'replacement'})
    assert changed.status_code==200 and changed.json()['has_password']
    assert 'replacement' not in changed.text
    store.execute("UPDATE jobs SET status='downloading' WHERE id=?",(ident,))
    assert admin.patch('/api/downloads/'+ident+'/password',json={'password':'other'}).status_code==409
    store.execute("UPDATE jobs SET status='failed' WHERE id=?",(ident,))
    assert admin.patch('/api/downloads/'+ident+'/password',json={'password':None}).json()['has_password'] is False
    assert store.one('SELECT download_password FROM jobs WHERE id=?',(ident,))['download_password'] is None
    assert admin.patch('/api/downloads/'+ident+'/password',json={'password':SECRET}).status_code==200
    assert admin.post('/api/downloads/'+ident+'/retry').json()['has_password'] is True
    admin.post('/api/downloads/'+ident+'/cancel')
    assert admin.delete('/api/downloads/'+ident).status_code==200
    assert store.one('SELECT id FROM jobs WHERE id=?',(ident,)) is None


def test_password_validation_and_scoped_tokens(admin,destination):
    for password in ('', 'x'*257,'secret\nvalue',{'secret':SECRET}):
        response=create(admin,destination,password)
        assert response.status_code==422 and SECRET not in response.text
    model=DownloadCreate(url='https://example.com/link',category='Pictures',password=SECRET)
    assert SECRET not in repr(model)
    token=admin.post('/api/tokens',json={'name':'Password sender'}).json()['token']
    headers={'Authorization':'Bearer '+token}
    response=admin.post('/api/downloads',headers=headers,json={'url':'https://example.com/token','category':'Pictures','password':SECRET})
    assert response.status_code==201 and response.json()['has_password']
    ident=response.json()['id']
    response=admin.patch('/api/downloads/'+ident+'/password',headers=headers,json={'password':'new'})
    assert response.status_code==200 and 'new' not in response.text
    assert admin.get('/api/openapi.json').json()['paths']['/api/downloads/{ident}/password']['patch']['security']


@pytest.mark.parametrize('exitcode',[0,1])
def test_queue_passes_password_only_through_worker_stdin(tmp_path,monkeypatch,exitcode):
    original=asyncio.create_subprocess_exec;calls=[]
    async def engine(*args,**kwargs):
        assert SECRET not in repr(args) and SECRET not in repr(kwargs.get('env'))
        script="import json,sys;spec=json.loads(sys.stdin.readline());assert spec['password']=="+repr(SECRET)+f";sys.exit({exitcode})"
        calls.append(args)
        return await original(sys.executable,'-c',script,**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',engine)
    async def scenario():
        root=tmp_path/'media';root.mkdir();store=Store(tmp_path/'db.sqlite3');insert(store,'job','downloading')
        store.execute('UPDATE jobs SET destination_path=?,download_password=?',(str(root),SECRET))
        queue=Queue(store,{'dir':tmp_path,'roots':[root],'job_timeout':10})
        await queue.execute(store.one('SELECT * FROM jobs'),store.get('settings'))
        row=store.one('SELECT * FROM jobs')
        assert row['status']==('failed' if exitcode else 'completed'),row['error']
        assert row['download_password']==(SECRET if exitcode else None)
        assert calls
    asyncio.run(scenario())


@pytest.mark.parametrize('kind',['folder','file'])
def test_real_filester_password_submission(kind,tmp_path):
    root=tmp_path/'media';root.mkdir();archive=tmp_path/'archive';archive.mkdir()
    if kind=='folder':
        content='''<meta property="og:title" content="Protected"><a href="/t/folder"><span>Created Nov 01, 2026</span><span>1 files</span><span>1 MB</span><div class="file-item" data-name="file.png" data-size="1 MB" data-date="2026-11-01T12:00:00Z"><a href='/d/FILE'><img src="/t/FILE"></button>'''
    else:
        content='''<meta property="og:title" content="file.png">'''
    protected='''<title>Password Required</title><form action="/unlock"><input name="nonce" value="fixture"></form>'''
    code=SCRIPT.replace('def send(self,request,**kwargs):','''
import socket,base64
socket.getaddrinfo=lambda host,port,*a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',port))]
content=spec.pop('content').encode();protected=spec.pop('protected').encode()
unlocked=False;submitted=False
secret=spec['password']
def send(self,request,**kwargs):
    global unlocked,submitted
    status=200
    if request.url.endswith('/unlock'):
        from urllib.parse import parse_qs
        body=request.body.decode() if isinstance(request.body,bytes) else request.body
        value=parse_qs(body)['password'][0]
        decoded=base64.b64decode(value).decode()
        assert decoded.startswith(secret+'|')
        unlocked=submitted=True;status=303;data=b''
    elif '/f/' in request.url or '/d/' in request.url:
        data=content if unlocked else protected
    elif '/v2/api/public/download' in request.url:
        assert unlocked
        data=json.dumps(dict(server='https://93.184.216.34',file='fixture.png',token='fixture')).encode()
    else:
        assert unlocked
        data=payload
''').replace('response.status_code=200','response.status_code=status').replace('str(len(payload))','str(len(data))').replace('io.BytesIO(payload)','io.BytesIO(data)')
    spec=dict(url='https://filester.me/'+('f' if kind=='folder' else 'd')+'/FIXTURE',destination_path=str(root),archive=str(archive),settings={**DEFAULTS,'organisation':'flat','retries':0},payload=PNG.hex(),password=SECRET,content=content,protected=protected)
    result=subprocess.run([sys.executable,'-c',code],input=json.dumps(spec)+'\n',capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
    assert 'private-link-password' not in result.stdout+result.stderr
    assert len(list(root.glob('*.png')))==1


def test_video_adapter_uses_link_password_not_account_login(tmp_path):
    script='''
import sys
import yt_dlp
from app.database.store import DEFAULTS
from app.downloads.video import install_video_support
class Fake:
    def __init__(self,params,*args,**kwargs):self.params=params
class Events:pass
yt_dlp.YoutubeDL=Fake
install_video_support(sys.argv[1],DEFAULTS,Events(),'fixture-private-password')
client=yt_dlp.YoutubeDL({})
assert client.params['videopassword']=='fixture-private-password'
assert 'password' not in client.params
# Without a user override, preserve a password supplied by a native extractor.
yt_dlp.YoutubeDL=Fake
install_video_support(sys.argv[1],DEFAULTS,Events())
assert yt_dlp.YoutubeDL({'videopassword':'native'}).params['videopassword']=='native'
'''
    result=subprocess.run([sys.executable,'-c',script,str(tmp_path)],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr
    assert 'fixture-private-password' not in result.stdout+result.stderr
