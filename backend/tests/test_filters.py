import io,json,os,sqlite3,subprocess,sys
from pathlib import Path
import pytest
from pydantic import ValidationError
from app.models.schemas import FileFilters
from app.downloads.filters import evaluate,requires_probe
from app.downloads.probe import describe,remote_metadata
from app.database.store import DEFAULTS
from test_video import media


@pytest.mark.parametrize('width,height,quality,orientation',[(640,480,'sd','landscape'),(720,1280,'720p','portrait'),(1920,1080,'1080p','landscape'),(2560,1440,'1440p','landscape'),(2160,3840,'4k','portrait'),(7680,4320,'8k','landscape'),(1080,1080,'1080p','square')])
def test_display_dimensions(width,height,quality,orientation):
    info=describe(dict(width=width,height=height))
    assert info['quality']==quality and info['orientation']==orientation


def test_filters_and_unknown_handling():
    options=FileFilters(enabled=True,min_size=10,max_size=100,min_duration=60,max_duration=600,qualities=['1080p'],orientations=['landscape'],include_unknown=False).model_dump()
    meta={'extension':'mp4'}
    info=describe(dict(width=1920,height=1080,duration=120,size=50))
    assert evaluate(options,meta,info)
    for change in [dict(width=720,height=1280),dict(duration=10),dict(size=200)]:assert not evaluate(options,meta,describe({**info,**change}))
    assert not evaluate(options,meta,{'size':50})
    assert evaluate({**options,'include_unknown':True},meta,{'size':50})
    assert evaluate(options,meta,{'size':50},defer_unknown=True) is None
    assert evaluate(options,{'extension':'jpg'},{'size':50})
    assert requires_probe(options,meta,{'size':50})
    assert not requires_probe({**options,'enabled':False},meta,{})


@pytest.mark.parametrize('values',[{'min_size':20,'max_size':10},{'min_duration':20,'max_duration':10},{'orientations':['diagonal']},{'qualities':['99k']},{'min_duration':float('inf')}])
def test_filter_validation(values):
    with pytest.raises(ValidationError):FileFilters(**values)


def test_job_filter_snapshot_and_overrides(admin,destination):
    assert admin.patch('/api/settings',json={'file_filters':{'enabled':True,'orientations':['landscape'],'verify_after_download':True},'publish_when_complete':False}).status_code==200
    created=admin.post('/api/downloads',json={'url':'https://example.com/one.mp4','destination_id':destination['id']})
    assert created.status_code==201,created.text
    job=created.json();assert job['file_filters']['orientations']==['landscape'] and job['staging_path']
    assert admin.patch('/api/settings',json={'file_filters':{'enabled':False}}).status_code==200
    assert admin.get('/api/downloads/'+job['id']).json()['file_filters']['enabled']
    other=admin.post('/api/downloads',json={'url':'https://example.com/two.mp4','destination_id':destination['id'],'file_filters':{'enabled':True,'qualities':['4k']}})
    assert other.status_code==201 and other.json()['file_filters']['qualities']==['4k']


def test_preview_policy_cannot_be_changed_after_listing(admin,destination,monkeypatch):
    async def preview(spec):return {'title':'Album','files':[{'id':'a'*64,'name':'one.mp4','available':True},{'id':'b'*64,'name':'two.mp4','available':True}]}
    monkeypatch.setattr('app.downloads.preview.preview_files',preview)
    token=admin.post('/api/downloads/preview',json={'url':'https://example.com/album','file_filters':{'enabled':True,'orientations':['landscape']}}).json()['preview_id']
    result=admin.post('/api/downloads',json={'url':'https://example.com/album','destination_id':destination['id'],'preview_id':token,'selected_files':['a'*64],'file_filters':{'enabled':True,'orientations':['portrait']}})
    assert result.status_code==409


class Response:
    def __init__(self,payload,start,end,total,ignore=False):
        self.status_code=200 if ignore else 206;self.url='https://93.184.216.34/video.mp4'
        self.headers={'Content-Length':str(total)} if ignore else {'Content-Range':f'bytes {start}-{end}/{total}'}
        self.payload=payload;self.closed=False
    def __enter__(self):return self
    def __exit__(self,*_):self.closed=True
    def iter_content(self,chunk_size):
        for i in range(0,len(self.payload),chunk_size):yield self.payload[i:i+chunk_size]


@pytest.mark.parametrize('ignore',[False,True])
def test_real_partial_mp4_probe_is_bounded(tmp_path,media,ignore,monkeypatch):
    payload=media[0].read_bytes();responses=[];requested=[]
    class Session:
        def get(self,url,headers,**kwargs):
            start,end=map(int,headers['Range'][6:].split('-'));requested.append((start,end))
            response=Response(payload if ignore else payload[start:end+1],start,end,len(payload),ignore);responses.append(response);return response
    # The bundled media helper remains local-only; no network transport is used.
    monkeypatch.setenv('MAGPIE_FFMPEG_DIR',str(media[2]))
    result=remote_metadata('https://93.184.216.34/video.mp4',{'extension':'mp4','size':len(payload)},Session(),tmp_path)
    assert result['width']==16 and result['height']==16 and result['orientation']=='square'
    assert result['duration']>0 and result['probe_bytes']<=2097152
    assert all(r.closed for r in responses) and not list(tmp_path.glob('probe-*'))


def test_invalid_range_does_not_get_trusted(tmp_path):
    class Session:
        def get(self,*a,**kw):return Response(b'not media',1,20,100)
    assert remote_metadata('https://93.184.216.34/video.mp4',{'extension':'mp4'},Session(),tmp_path)['width'] is None


def test_probe_blocks_private_url(tmp_path):
    class Session:
        def get(self,*a,**kw):raise AssertionError('No private HTTP request')
    result=remote_metadata('http://127.0.0.1/video.mp4',{'extension':'mp4'},Session(),tmp_path)
    assert result['width'] is None and result['probe_bytes']==0


@pytest.mark.parametrize('mode',['known','after','size'])
def test_real_worker_filters_before_archiving_or_publication(tmp_path,media,mode):
    after=mode=='after'
    from test_engine import SCRIPT
    payload=media[0].read_bytes()
    script=SCRIPT.replace("'Content-Type':'image/png'","'Content-Type':'video/mp4'").replace('sys.exit(run(spec))', '''
import socket
from gallery_dl.extractor.bunkr import BunkrAlbumExtractor
socket.getaddrinfo=lambda host,port,*a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',port))]
BunkrAlbumExtractor.fetch_album=lambda self,ident: ([{'file':'https://93.184.216.34/video.mp4','name':'video.mp4','id':'fixture',**spec.pop('known_metadata',{})}],{'album_id':'fixture','album_name':'Album','count':1})
sys.exit(run(spec))
''')
    root=tmp_path/'media';root.mkdir();final=tmp_path/'final';final.mkdir();shared=tmp_path/'archive';private=shared/'jobs/job';private.mkdir(parents=True)
    filters=FileFilters(enabled=True,orientations=['landscape'],include_unknown=False,probe_metadata=False,verify_after_download=after).model_dump()
    known={} if after else {'width':16,'height':16}
    if mode=='size':
        filters.update(orientations=[],min_size=len(payload)+1)
        known={'size':len(payload)+1000}
        (root/'previous.bin').write_bytes(b'k'*(len(payload)+10))
    spec=dict(url='https://bunkr.cr/a/FIXTURE',destination_path=str(root),archive=str(private),publish_destination=str(final),published_archive=str(shared),job_id='job',settings={**DEFAULTS,'file_filters':filters},known_metadata=known,payload=payload.hex())
    result=subprocess.run([sys.executable,'-c',script],input=json.dumps(spec)+'\n',capture_output=True,text=True,timeout=25,env={**os.environ,'MAGPIE_FFMPEG_DIR':str(media[2])})
    assert result.returncode==0,result.stdout+result.stderr
    events=[json.loads(line) for line in result.stdout.splitlines()]
    assert any(e.get('filtered_files')==1 and e.get('skipped')==1 for e in events)
    assert not any(e.get('files') for e in events)
    assert not list(root.rglob('*.part')) and not list(root.rglob('*.mp4')) and not list(final.rglob('*.mp4'))
    if mode=='size':assert (final/'previous.bin').read_bytes()==b'k'*(len(payload)+10)
    with sqlite3.connect(private/'archive.sqlite3') as db:assert db.execute('SELECT count(*) FROM archive').fetchone()[0]==0


def test_mp4_movie_header_dimensions(tmp_path,media):
    import struct
    from app.downloads.probe import mp4_dimensions
    data=media[0].read_bytes();offset=0;movie=None
    while offset+8<=len(data):
        size,kind=struct.unpack('>I4s',data[offset:offset+8])
        if kind==b'moov':movie=data[offset:offset+size];break
        offset+=size
    assert movie and mp4_dimensions(movie)=={'width':16,'height':16}
    assert mp4_dimensions(movie[:40])=={}
