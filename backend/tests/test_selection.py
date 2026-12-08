import json
import pytest
from app.downloads.selection import file_identity

URL='https://pixeldrain.com/l/TESTALBUM'
FIRST='a'*64;SECOND='b'*64;BLOCKED='c'*64

@pytest.fixture
def listing(monkeypatch):
    async def preview(spec):
        return {'title':'Example album','files':[{'id':FIRST,'name':'one.jpg','size':10,'available':True},{'id':SECOND,'name':'two.mp4','size':20,'available':True},{'id':BLOCKED,'name':'blocked.zip','size':None,'available':False}]}
    monkeypatch.setattr('app.downloads.preview.preview_files',preview)


def test_preview_requires_authentication(client):
    assert client.post('/api/downloads/preview',json={'url':URL}).status_code==401


def test_selection_persists_and_total_uses_selected_subset(admin,destination,listing):
    preview=admin.post('/api/downloads/preview',json={'url':URL,'password':'link secret'})
    assert preview.status_code==200,preview.text
    token=preview.json()['preview_id']
    body={'url':URL,'destination_id':destination['id'],'password':'link secret','preview_id':token,'selected_files':[SECOND]}
    created=admin.post('/api/downloads',json=body)
    assert created.status_code==201,created.text
    assert created.json()['total_files']==1
    row=admin.app_ref.state.store.one('SELECT * FROM jobs WHERE id=?',(created.json()['id'],))
    assert json.loads(row['selected_files'])==[SECOND]
    assert 'link secret' not in preview.text and 'link secret' not in created.text
    assert admin.post('/api/downloads',json=body).status_code==409


@pytest.mark.parametrize('change',[{'url':'https://pixeldrain.com/l/OTHER'},{'password':'changed'},{'selected_files':[BLOCKED]},{'selected_files':['d'*64]}])
def test_rejects_changed_or_unavailable_selection(admin,destination,listing,change):
    preview=admin.post('/api/downloads/preview',json={'url':URL}).json()
    result=admin.post('/api/downloads',json={'url':URL,'destination_id':destination['id'],'preview_id':preview['preview_id'],'selected_files':[FIRST],**change})
    assert result.status_code in (409,422)
    assert admin.app_ref.state.store.all('SELECT * FROM jobs')==[]


def test_expired_selection_and_scoped_api_tokens(admin,destination,listing):
    token=admin.post('/api/tokens',json={'name':'test'}).json()['token']
    headers={'Authorization':'Bearer '+token}
    preview=admin.post('/api/downloads/preview',json={'url':URL},headers=headers)
    assert preview.status_code==200,preview.text
    ident=preview.json()['preview_id']
    body={'url':URL,'destination_id':destination['id'],'preview_id':ident,'selected_files':[FIRST]}
    assert admin.post('/api/downloads',json=body).status_code==409
    admin.app_ref.state.store.execute('UPDATE download_previews SET expires=0')
    assert admin.post('/api/downloads',json=body,headers=headers).status_code==409


def test_direct_file_skips_metadata_listing(admin,monkeypatch):
    async def no_request(spec):raise AssertionError('Must not request singleton metadata')
    monkeypatch.setattr('app.downloads.preview.preview_files',no_request)
    result=admin.post('/api/downloads/preview',json={'url':'https://pixeldrain.com/u/FILEID'})
    assert result.status_code==200 and result.json()['single_file']


def test_identity_ignores_signed_query_but_detects_file_changes():
    meta={'id':'file','filename':'one','extension':'jpg','num':1}
    first=file_identity('site','https://example.com/media?token=first',meta)
    assert first==file_identity('site','https://example.com/media?token=second',meta)
    assert first!=file_identity('site','https://example.com/media',dict(meta,filename='other'))


def test_real_pixeldrain_preview_and_selected_download(tmp_path):
    import subprocess,sys
    from test_engine import PNG
    from app.database.store import DEFAULTS
    album={'id':'TESTALBUM','title':'Example','date_created':'2026-01-01T00:00:00Z','file_count':3,'files':[
        {'id':'first','name':'one.png','size':len(PNG),'date_upload':'2026-01-01T00:00:00Z'},
        {'id':'second','name':'two.png','size':len(PNG),'date_upload':'2026-01-01T00:00:00Z'},
        {'id':'blocked','name':'blocked.png','size':len(PNG),'date_upload':'2026-01-01T00:00:00Z','availability':'file_rate_limited_captcha_required'}]}
    script='''
import io,json,sys,socket,requests
from urllib3.response import HTTPResponse
spec=json.loads(sys.stdin.readline())
mode=spec.pop('mode');album=spec.pop('album');payload=bytes.fromhex(spec.pop('payload'))
socket.getaddrinfo=lambda host,port,*a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',port))]
def send(self,request,**kwargs):
    if '/api/list/' in request.url:
        content=json.dumps(album).encode();kind='application/json'
    else:
        assert mode=='download','Preview must never request media'
        assert '/api/file/second' in request.url,'Unselected or blocked media requested'
        content=payload;kind='image/png'
    response=requests.Response();response.status_code=200;response.url=request.url;response.request=request
    response.headers={'Content-Type':kind,'Content-Length':str(len(content))}
    response.raw=HTTPResponse(body=io.BytesIO(content),headers=response.headers,preload_content=False)
    return response
requests.adapters.HTTPAdapter.send=send
if mode=='preview':
    from app.downloads.preview import run
    print(json.dumps(run(spec)))
else:
    from app.downloads.worker import run
    sys.exit(run(spec))
'''
    root=tmp_path/'media';root.mkdir();archive=tmp_path/'archive';archive.mkdir()
    spec=dict(url=URL,root=str(root),destination_path=str(root),archive=str(archive),settings={**DEFAULTS,'organisation':'flat','filename':'{filename}.{extension}'},album=album,payload=PNG.hex())
    def execute(mode,**extra):
        result=subprocess.run([sys.executable,'-c',script],input=json.dumps({**spec,'mode':mode,**extra})+'\n',capture_output=True,text=True,timeout=20)
        assert result.returncode==0,result.stdout+result.stderr
        return [json.loads(line) for line in result.stdout.splitlines()]
    preview=execute('preview')[0]
    assert len(preview['files'])==3 and not preview['files'][2]['available']
    assert not preview['single_file']
    assert not list(root.rglob('*.png')) and not (archive/'archive.sqlite3').exists()
    selected=[preview['files'][1]['id']]
    events=execute('download',selected_files=selected)
    assert any(e.get('total_files')==1 for e in events)
    assert any(e.get('files')==1 for e in events)
    assert list(root.glob('*.png'))==[root/'two.png']
    # A retry retains the subset and skips its archived file, not other members.
    events=execute('download',selected_files=selected)
    assert any(e.get('previously_downloaded')==1 for e in events)
    # Disappearing selected files must fail, not publish a misleading success.
    spec['album']={**album,'files':[album['files'][0]]}
    result=subprocess.run([sys.executable,'-c',script],input=json.dumps({**spec,'mode':'download','selected_files':selected})+'\n',capture_output=True,text=True,timeout=20)
    assert result.returncode!=0 and 'selected files are missing' in result.stdout
    # A one-file album uses the same automatic path as an individual media URL.
    spec['album']={**album,'file_count':1,'files':[album['files'][1]]}
    single=execute('preview')[0]
    assert single['single_file'] and len(single['files'])==1


@pytest.mark.parametrize('code,timeout,message',[("import sys,time;sys.stdin.readline();time.sleep(30)",.1,'timed out'),("import sys;sys.stdin.readline();print('x'*10000,flush=True)",5,'size limit')])
def test_listing_process_is_bounded_and_terminated(tmp_path,monkeypatch,code,timeout,message):
    import asyncio,sys
    from app.downloads import preview
    original=asyncio.create_subprocess_exec;processes=[]
    async def spawn(*args,**kwargs):
        child=await original(sys.executable,'-c',code,**kwargs);processes.append(child);return child
    monkeypatch.setattr(asyncio,'create_subprocess_exec',spawn)
    monkeypatch.setattr(preview,'MAX_OUTPUT',1000)
    async def check():
        with pytest.raises(ValueError,match=message):await preview.preview_files({'url':URL,'root':str(tmp_path)},timeout=timeout)
        assert processes and all(p.returncode is not None for p in processes)
    asyncio.run(check())


@pytest.mark.parametrize('value,expected',[(None,True),('public',True),('unlisted',True),('private',False),('needs_auth',False),('premium_only',False),('subscriber_only',False)])
def test_video_visibility_is_not_a_pixeldrain_error(value,expected):
    from app.downloads.selection import file_available
    assert file_available('ytdl',{'availability':value}) is expected
    assert file_available('video_site',{'availability':value,'_ytdl_info_dict':{}}) is expected
    assert not file_available('pixeldrain',{'availability':'file_rate_limited_captcha_required'})


def test_single_video_preview_returns_no_selection_token(admin,monkeypatch):
    async def preview(spec):
        return {'single_file':True,'title':'Video','files':[{'id':FIRST,'name':'Video','available':True}]}
    monkeypatch.setattr('app.downloads.preview.preview_files',preview)
    result=admin.post('/api/downloads/preview',json={'url':'https://www.youtube.com/watch?v=abcdefghijk'})
    assert result.status_code==200 and result.json()['single_file'] and result.json()['preview_id'] is None
    assert admin.app_ref.state.store.all('SELECT * FROM download_previews')==[]
