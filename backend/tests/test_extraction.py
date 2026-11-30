import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
import pytest
from app.downloads.extraction import ArchiveError,extract_archives,already_published,mark_published
from app.models.schemas import ArchiveOptions
from test_engine import SCRIPT


def setup(tmp_path,**options):
    root=tmp_path/'stage';root.mkdir();state=tmp_path/'state';state.mkdir()
    return root,state,ArchiveOptions(extract_archives=True,**options).model_dump()


def zip_file(path,contents):
    with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,value in contents.items():archive.writestr(name,value)


def candidates(*paths):return {p.name:{'original':p.name,'native':p.name} for p in paths}


@pytest.mark.parametrize('remove',[False,True])
def test_zip_extract_keep_or_remove_and_retry(tmp_path,remove):
    root,state,opts=setup(tmp_path,delete_archives=remove)
    source=root/'album.zip';zip_file(source,{'nested/photo.jpg':b'media','movie.mp4':b'video'})
    records=candidates(source)
    outputs=extract_archives(root,state,opts,records)
    assert (root/'album/nested/photo.jpg').read_bytes()==b'media'
    assert (root/'album/movie.mp4').read_bytes()==b'video'
    assert source.exists() is (not remove)
    assert outputs=={Path('album/nested/photo.jpg'),Path('album/movie.mp4')}
    again=extract_archives(root,state,opts,records)
    assert again==outputs and not list(root.glob('.magpie-extract-*'))


def test_tar_and_real_7z_rar(tmp_path):
    fixtures=Path(__file__).parent/'fixtures/archives'
    for i,fixture in enumerate([*fixtures.glob('*.7z'),*fixtures.glob('*blake2.rar')]):
        base=tmp_path/str(i);base.mkdir();root,state,opts=setup(base)
        source=root/fixture.name;shutil.copyfile(fixture,source)
        output=extract_archives(root,state,opts,candidates(source))
        assert output and all((root/p).is_file() for p in output)
        assert not source.exists()
    base=tmp_path/'tar';base.mkdir();root,state,opts=setup(base)
    source=root/'album.tar.gz'
    with tarfile.open(source,'w:gz') as archive:
        info=tarfile.TarInfo('folder/file.txt');info.size=5;archive.addfile(info,io.BytesIO(b'hello'))
    assert extract_archives(root,state,opts,candidates(source))=={Path('album/folder/file.txt')}


def test_multipart_rar_uses_original_names_despite_ids_and_tags(tmp_path):
    root,state,opts=setup(tmp_path)
    fixtures=Path(__file__).parent/'fixtures/archives'
    files=sorted(fixtures.glob('*single_file.part*.rar'))
    assert len(files)==3
    records={}
    for index,fixture in enumerate(files):
        source=root/f'Tag - {index:03} id{index} {fixture.name}'
        shutil.copyfile(fixture,source)
        records[source.name]={'original':fixture.name,'native':f'{index:03} id{index} {fixture.name}'}
    output=extract_archives(root,state,opts,records)
    assert output and all((root/path).is_file() for path in output)
    assert not list(root.glob('*.rar'))


def test_missing_or_corrupt_volumes_are_preserved(tmp_path):
    root,state,opts=setup(tmp_path)
    fixture=next((Path(__file__).parent/'fixtures/archives').glob('*single_file.part1.rar'))
    source=root/fixture.name;shutil.copyfile(fixture,source)
    with pytest.raises((ArchiveError,OSError)):extract_archives(root,state,opts,candidates(source))
    assert source.exists() and not list(root.glob('.magpie-extract-*'))


@pytest.mark.parametrize('name',['../escape.txt','/escape.txt','C:/escape.txt','folder/../../escape','folder\\..\\..\\escape','.magpie-work/file'])
def test_unsafe_paths_never_escape(tmp_path,name):
    root,state,opts=setup(tmp_path);source=root/'bad.zip';zip_file(source,{name:b'evil'})
    with pytest.raises(ArchiveError):extract_archives(root,state,opts,candidates(source))
    assert source.exists() and not (tmp_path/'escape.txt').exists()
    assert not list(root.glob('.magpie-extract-*'))


@pytest.mark.parametrize('kind',[tarfile.SYMTYPE,tarfile.LNKTYPE,tarfile.FIFOTYPE,tarfile.CHRTYPE])
def test_links_and_special_files_are_rejected(tmp_path,kind):
    root,state,opts=setup(tmp_path);source=root/'bad.tar'
    with tarfile.open(source,'w') as archive:
        info=tarfile.TarInfo('bad');info.type=kind;info.linkname='../outside';archive.addfile(info)
    with pytest.raises(ArchiveError):extract_archives(root,state,opts,candidates(source))
    assert source.exists()


def test_limits_collisions_and_failure_keep_all_originals(tmp_path):
    root,state,opts=setup(tmp_path,archive_max_files=1)
    source=root/'two.zip';zip_file(source,{'one':b'1','two':b'2'})
    with pytest.raises(ArchiveError):extract_archives(root,state,opts,candidates(source))
    assert source.exists()
    opts['archive_max_files']=100
    (root/'two').mkdir();(root/'two/one').write_bytes(b'published')
    with pytest.raises(FileExistsError):extract_archives(root,state,opts,candidates(source))
    assert (root/'two/one').read_bytes()==b'published' and source.exists()
    (root/'two/one').unlink()
    broken=root/'broken.zip';broken.write_bytes(b'not an archive')
    # Reset the source inventory to model a new complete download job.
    (state/'extraction.json').unlink()
    with pytest.raises(ArchiveError):extract_archives(root,state,opts,candidates(source,broken))
    assert source.exists() and broken.exists()
    broken.unlink();zip_file(broken,{'fixed':b'ok'})
    output=extract_archives(root,state,opts,candidates(source,broken))
    assert output and not source.exists() and not broken.exists()


def test_bomb_size_and_output_symlink_are_blocked(tmp_path):
    root,state,opts=setup(tmp_path,archive_max_bytes=1048576)
    source=root/'bomb.zip';zip_file(source,{'big':b'0'*2097152})
    with pytest.raises(ArchiveError):extract_archives(root,state,opts,candidates(source))
    assert source.exists()
    source.unlink();zip_file(source,{'small':b'ok'})
    outside=tmp_path/'outside';outside.mkdir();(root/'bomb').symlink_to(outside,target_is_directory=True)
    with pytest.raises(OSError):extract_archives(root,state,opts,candidates(source))
    assert list(outside.iterdir())==[] and source.exists()


def test_nested_archives_are_not_recursively_extracted(tmp_path):
    root,state,opts=setup(tmp_path)
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as inner:inner.writestr('inner.txt',b'inner')
    source=root/'outer.zip';zip_file(source,{'inner.zip':data.getvalue()})
    records=candidates(source);output=extract_archives(root,state,opts,records)
    assert Path('outer/inner.zip') in output
    # A retry must not discover and unpack the nested archive as a new source.
    extract_archives(root,state,opts,candidates(root/'outer/inner.zip'))
    assert not (root/'outer/inner').exists()


def test_publication_commit_recovery(tmp_path):
    from app.downloads.staging import publish_files
    root,state,opts=setup(tmp_path);source=root/'album.zip';zip_file(source,{'file.txt':b'data'})
    extract_archives(root,state,opts,candidates(source))
    destination=tmp_path/'final';destination.mkdir()
    mapper=lambda path:path.with_name('Tag - '+path.name)
    publish_files(root,destination,'job',mapper=mapper)
    mark_published(state,destination,mapper)
    shutil.rmtree(root);root.mkdir()
    assert already_published(state,destination)
    assert (destination/'album/Tag - file.txt').read_bytes()==b'data'


def test_settings_snapshot_stages_new_jobs_only(admin,destination):
    before=admin.post('/api/downloads',json={'url':'https://example.com/before','category':'Pictures'}).json()
    assert admin.patch('/api/settings',json={'extract_archives':True,'delete_archives':True,'publish_when_complete':False}).status_code==200
    after=admin.post('/api/downloads',json={'url':'https://example.com/after','category':'Pictures'}).json()
    assert after['staging_path'] and after['archive_options']['extract_archives']
    assert not admin.get('/api/downloads/'+before['id']).json()['archive_options']['extract_archives']
    assert admin.patch('/api/settings',json={'archive_max_bytes':0}).status_code==422


@pytest.mark.parametrize('position',['start','end'])
@pytest.mark.parametrize('mode',['organised','flat','flat_gallery'])
@pytest.mark.parametrize('live',[False,True])
def test_real_worker_download_extract_and_publish(tmp_path,live,mode,position):
    root=tmp_path/'stage';root.mkdir();destination=tmp_path/'final';destination.mkdir()
    archive=tmp_path/'archive';archive.mkdir();private=archive/'jobs/job';private.mkdir(parents=True)
    payload=io.BytesIO()
    with zipfile.ZipFile(payload,'w') as zipped:zipped.writestr('nested/media.mp4',b'media')
    # Without a live naming control, the production worker still uses its own
    # isolated source inventory and native engine/archive lifecycle.
    script=SCRIPT.replace("'Content-Type':'image/png'","'Content-Type':'application/zip'").replace('sys.exit(run(spec))', '''
import socket
from gallery_dl.extractor.filester import FilesterFileExtractor
from gallery_dl.extractor.common import Message
socket.getaddrinfo=lambda host,port,*a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',port))]
def items(self):
    data=dict(filename='album',extension='zip',id='fixture',album_name='Summer')
    yield Message.Directory,'',data
    yield Message.Url,'https://93.184.216.34/album.zip',data
FilesterFileExtractor.items=items
sys.exit(run(spec))
''')
    spec=dict(url='https://filester.me/d/FIXTURE',destination_path=str(root),archive=str(private),publish_destination=str(destination),published_archive=str(archive),job_id='job',settings={**ArchiveOptions(extract_archives=True).model_dump(),'organisation':mode,'directory':[],'filename':'{filename}.{extension}'},payload=payload.getvalue().hex())
    if live:
        control=tmp_path/'control.json';control.write_text(json.dumps(dict(custom_fields={'tag':'Latest'},filename_position=position,frozen=True)))
        spec.update(naming_control=str(control),filename_baseline=dict(custom_fields={'tag':'Old'},filename_position=position))
    result=subprocess.run([sys.executable,'-c',script],input=json.dumps(spec)+'\n',capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
    name=('Summer - ' if mode=='flat_gallery' and live else '')+'media.mp4'
    if live:name='Latest - '+name if position=='start' else name[:-4]+' - Latest.mp4'
    target=destination/(Path('filester/album/nested')/name if mode=='organised' else Path(name))
    assert target.exists(),[str(p.relative_to(destination)) for p in destination.rglob('*')]
    assert target.read_bytes()==b'media'
    assert not list(destination.glob('*.zip')) and not list(root.iterdir())
    events=[json.loads(line) for line in result.stdout.splitlines()]
    assert any(e.get('phase')=='extracting' for e in events)
    assert any(e.get('extracted_files')==1 for e in events)
    # A restart after publication must complete without contacting the source.
    again=subprocess.run([sys.executable,'-c',script.replace('requests.adapters.HTTPAdapter.send=send',"requests.adapters.HTTPAdapter.send=lambda *a,**kw: (_ for _ in ()).throw(AssertionError('unexpected request'))")],input=json.dumps(spec)+'\n',capture_output=True,text=True,timeout=20)
    assert again.returncode==0,again.stdout+again.stderr


def test_encrypted_archive_keeps_original(tmp_path):
    root,state,opts=setup(tmp_path)
    source=root/'protected.zip'
    shutil.copyfile(Path(__file__).parent/'fixtures/archives/test_read_format_zip_traditional_encryption_data.zip',source)
    with pytest.raises(ArchiveError):extract_archives(root,state,opts,candidates(source))
    assert source.exists()


def test_split_7z_volumes(tmp_path):
    root,state,opts=setup(tmp_path)
    data=(Path(__file__).parent/'fixtures/archives/test_read_format_7zip_bcj2_copy_1.7z').read_bytes()
    first=root/'bundle.7z.001';second=root/'bundle.7z.002'
    first.write_bytes(data[:len(data)//2]);second.write_bytes(data[len(data)//2:])
    assert extract_archives(root,state,opts,candidates(first,second))
    assert not first.exists() and not second.exists()


def test_archive_source_symlink_is_not_followed(tmp_path):
    root,state,opts=setup(tmp_path)
    outside=tmp_path/'outside.zip';zip_file(outside,{'file':b'data'})
    source=root/'linked.zip';source.symlink_to(outside)
    with pytest.raises(OSError):extract_archives(root,state,opts,candidates(source))
    assert outside.exists() and source.is_symlink()


@pytest.mark.parametrize('mode',['flat','flat_gallery'])
def test_flattened_archive_layout_and_collisions(tmp_path,mode):
    root,state,opts=setup(tmp_path)
    opts['organisation']=mode
    source=root/'album.zip';zip_file(source,{'nested/photo.jpg':b'media','movie.mp4':b'video'})
    records=candidates(source);records[source.name]['gallery']='Summer'
    prefix='Summer - ' if mode=='flat_gallery' else ''
    output=extract_archives(root,state,opts,records)
    assert output=={Path(prefix+'photo.jpg'),Path(prefix+'movie.mp4')}
    assert all((root/path).is_file() for path in output)
    assert not (root/'album').exists()
    assert extract_archives(root,state,opts,records)==output
    other=tmp_path/'collision';other.mkdir();root,state,opts=setup(other);opts['organisation']=mode
    source=root/'duplicates.zip';zip_file(source,{'one/file.txt':b'one','two/file.txt':b'two'})
    with pytest.raises(ArchiveError,match='collide'):extract_archives(root,state,opts,candidates(source))
    assert source.exists() and not (root/'file.txt').exists()


def test_flat_gallery_without_title_uses_plain_filename(tmp_path):
    root,state,opts=setup(tmp_path);opts['organisation']='flat_gallery'
    source=root/'album.zip';zip_file(source,{'nested/file.txt':b'data'})
    assert extract_archives(root,state,opts,candidates(source))=={Path('file.txt')}


def test_flat_collisions_across_archives_preserve_all_originals(tmp_path):
    root,state,opts=setup(tmp_path);opts['organisation']='flat'
    first=root/'one.zip';second=root/'two.zip'
    zip_file(first,{'folder/file.txt':b'one'});zip_file(second,{'other/file.txt':b'two'})
    with pytest.raises(ArchiveError,match='collide'):extract_archives(root,state,opts,candidates(first,second))
    assert first.exists() and second.exists()
    assert (root/'file.txt').read_bytes()==b'one'
