from pathlib import Path
import asyncio
import os
import pytest
from app.downloads.staging import remove_job_staging
from app.database.store import Store
from app.downloads.queue import Queue
from test_queue import insert,wait_until


def staged_job(admin,destination,name,status='failed'):
    job=admin.post('/api/downloads',json={'url':'https://example.com/'+name,'destination_id':destination['id']}).json()
    admin.app_ref.state.store.execute('UPDATE jobs SET status=? WHERE id=?',(status,job['id']))
    stage=Path(job['staging_path']);(stage/'nested').mkdir(parents=True)
    (stage/'nested'/'done.jpg').write_bytes(b'staged')
    (stage/'unfinished.mp4.part').write_bytes(b'partial')
    return job,stage


@pytest.mark.parametrize('status',['completed','failed','cancelled','interrupted','partially_complete'])
def test_delete_job_removes_staging_but_keeps_published_files(admin,destination,status):
    job,stage=staged_job(admin,destination,'gallery',status)
    published=Path(destination['path'])/'keep.jpg';published.write_bytes(b'published')
    # Same-filesystem publication may leave a hard link in staging. Removing
    # that link must not remove the published copy.
    os.link(published,stage/'published-link.jpg')
    result=admin.delete('/api/downloads/'+job['id'])
    assert result.status_code==200,result.text
    assert not stage.exists() and published.read_bytes()==b'published'
    assert admin.get('/api/downloads/'+job['id']).status_code==404


def test_bulk_clear_keeps_active_jobs_and_their_staging(admin,destination):
    failed,stage=staged_job(admin,destination,'failed')
    active,live=staged_job(admin,destination,'active','downloading')
    published=Path(destination['path'])/'keep.jpg';published.write_bytes(b'published')
    assert admin.delete('/api/downloads/'+active['id']).status_code==409
    assert live.exists()
    result=admin.delete('/api/downloads')
    assert result.status_code==200,result.text
    assert not stage.exists() and (live/'unfinished.mp4.part').exists()
    assert published.read_bytes()==b'published'
    assert [r['id'] for r in admin.get('/api/downloads').json()]==[active['id']]


def test_cleanup_failure_keeps_history_and_can_be_retried(admin,destination,monkeypatch):
    job,stage=staged_job(admin,destination,'gallery')
    import app.downloads.staging as module
    original=module.remove_job_staging
    def fail(*args,**kwargs):raise PermissionError('private filesystem detail')
    monkeypatch.setattr(module,'remove_job_staging',fail)
    result=admin.delete('/api/downloads/'+job['id'])
    assert result.status_code==409 and 'private filesystem detail' not in result.text
    assert admin.get('/api/downloads/'+job['id']).json()['cleanup_pending'] is True and stage.exists()
    assert admin.post('/api/downloads/'+job['id']+'/retry').status_code==409
    assert admin.post('/api/downloads/'+job['id']+'/finish-available').status_code==409
    assert admin.patch('/api/downloads/'+job['id']+'/password',json={'password':'test'}).status_code==409
    assert admin.patch('/api/downloads/'+job['id'],json={'custom_fields':{}}).status_code==409
    monkeypatch.setattr(module,'remove_job_staging',original)
    assert admin.delete('/api/downloads/'+job['id']).status_code==200
    assert not stage.exists()


def test_api_tokens_get_the_same_staging_cleanup(admin,destination):
    job,stage=staged_job(admin,destination,'gallery')
    token=admin.post('/api/tokens',json={'name':'Cleanup client'}).json()['token']
    result=admin.delete('/api/downloads/'+job['id'],headers={'Authorization':'Bearer '+token})
    assert result.status_code==200 and not stage.exists()


def test_cleanup_does_not_follow_symlinks_or_delete_other_locations(tmp_path):
    root=tmp_path/'root';root.mkdir();stage=root/'stage'/'job';stage.mkdir(parents=True)
    final=root/'final';final.mkdir();outside=tmp_path/'outside';outside.mkdir()
    (outside/'keep.jpg').write_bytes(b'outside')
    (outside/'job').mkdir()
    (outside/'job'/'keep.jpg').write_bytes(b'outside')
    row={'id':'job','staging_path':str(stage),'destination_path':str(final)}
    with pytest.raises(ValueError):remove_job_staging({**row,'staging_path':str(outside)},[root])
    with pytest.raises(ValueError):remove_job_staging({**row,'staging_path':str(outside/'job')},[root])
    assert (outside/'job'/'keep.jpg').read_bytes()==b'outside'
    with pytest.raises(ValueError):remove_job_staging({**row,'staging_path':str(stage/'..'/'job')},[root])
    with pytest.raises(ValueError):remove_job_staging(row,[root,stage])
    with pytest.raises(ValueError):remove_job_staging(row,[root],protected_paths=[stage/'published'])
    with pytest.raises(ValueError):remove_job_staging(row,[root],other_staging_paths=[stage/'another-job'])
    stage.rmdir();stage.symlink_to(outside,target_is_directory=True)
    with pytest.raises(ValueError):remove_job_staging(row,[root])
    stage.unlink();stage.mkdir();(stage/'link').symlink_to(outside,target_is_directory=True)
    remove_job_staging(row,[root])
    assert not stage.exists() and (outside/'keep.jpg').read_bytes()==b'outside'
    # Already-removed staging folders are harmless and are not recreated.
    remove_job_staging(row,[root])
    assert not stage.exists()


def test_swapped_parent_does_not_redirect_cleanup(tmp_path,monkeypatch):
    import shutil
    root=tmp_path/'root';root.mkdir();parent=root/'stage';stage=parent/'job';stage.mkdir(parents=True)
    (stage/'remove.part').write_bytes(b'partial')
    outside=tmp_path/'outside';(outside/'job').mkdir(parents=True)
    (outside/'job'/'keep.jpg').write_bytes(b'published')
    final=root/'final';final.mkdir()
    original=shutil.rmtree
    def swap(name,**kwargs):
        parent.rename(root/'old-stage');parent.symlink_to(outside,target_is_directory=True)
        return original(name,**kwargs)
    swap.avoids_symlink_attacks=True
    monkeypatch.setattr(shutil,'rmtree',swap)
    remove_job_staging({'id':'job','staging_path':str(stage),'destination_path':str(final)},[root])
    assert not (root/'old-stage'/'job').exists()
    assert (outside/'job'/'keep.jpg').read_bytes()==b'published'


def test_retention_keeps_cleanup_records_for_staged_files(tmp_path,monkeypatch):
    import time
    from types import SimpleNamespace
    import app.downloads.queue as queue_module
    # Startup maintenance must also run during the host's first hour after boot.
    monkeypatch.setattr(queue_module,'time',SimpleNamespace(monotonic=lambda:30,time=time.time))
    async def scenario():
        store=Store(tmp_path/'db.sqlite3');stage=tmp_path/'stage'/'retained';stage.mkdir(parents=True)
        (stage/'keep.part').write_bytes(b'partial')
        insert(store,'retained','failed');insert(store,'expired','completed')
        store.execute("UPDATE jobs SET completed_at='2000-01-01T00:00:00+00:00'")
        store.execute("UPDATE jobs SET staging_path=? WHERE id='retained'",(str(stage),))
        q=Queue(store,{'dir':tmp_path})
        await q.start()
        try:
            await wait_until(lambda:store.one("SELECT id FROM jobs WHERE id='expired'") is None)
            assert store.one("SELECT id FROM jobs WHERE id='retained'")
            assert (stage/'keep.part').read_bytes()==b'partial'
        finally:await q.stop()
    asyncio.run(scenario())


def test_cleanup_protects_other_jobs_published_destinations(admin,destination):
    first,stage=staged_job(admin,destination,'first')
    second,other=staged_job(admin,destination,'second','downloading')
    published=stage/'published';published.mkdir();(published/'keep.jpg').write_bytes(b'published')
    admin.app_ref.state.store.execute('UPDATE jobs SET destination_path=? WHERE id=?',(str(published),second['id']))
    assert admin.delete('/api/downloads/'+first['id']).status_code==409
    assert (published/'keep.jpg').read_bytes()==b'published'
    assert admin.get('/api/downloads/'+first['id']).status_code==200


def test_bulk_failure_keeps_records_for_cleanup_retry(admin,destination,monkeypatch):
    first,a=staged_job(admin,destination,'first');second,b=staged_job(admin,destination,'second')
    import app.downloads.staging as module
    original=module.remove_job_staging
    def fail_second(row,*args,**kwargs):
        if row['id']==second['id']:raise PermissionError('fixture')
        return original(row,*args,**kwargs)
    monkeypatch.setattr(module,'remove_job_staging',fail_second)
    assert admin.delete('/api/downloads').status_code==409
    assert len(admin.get('/api/downloads').json())==2 and b.exists()
    monkeypatch.setattr(module,'remove_job_staging',original)
    assert admin.delete('/api/downloads').status_code==200
    assert admin.get('/api/downloads').json()==[] and not a.exists() and not b.exists()


def test_pending_deletion_is_not_resumed_after_restart(tmp_path):
    async def scenario():
        store=Store(tmp_path/'db.sqlite3')
        settings=store.get('settings');settings['resume_interrupted']=True;store.set('settings',settings)
        insert(store,'deleting','interrupted');insert(store,'retry','interrupted')
        store.execute("UPDATE jobs SET cleanup_pending=1,completed_at='2000-01-01T00:00:00+00:00' WHERE id='deleting'")
        q=Queue(store,{'dir':tmp_path});started=[]
        async def execute(row,settings):
            started.append(row['id'])
            store.execute("UPDATE jobs SET status='completed' WHERE id=?",(row['id'],))
        q.execute=execute;await q.start()
        try:
            await wait_until(lambda:store.one("SELECT status FROM jobs WHERE id='retry'")['status']=='completed')
            assert started==['retry']
            row=Store(tmp_path/'db.sqlite3').one("SELECT * FROM jobs WHERE id='deleting'")
            assert row['cleanup_pending']==1 and row['status']=='interrupted'
        finally:await q.stop()
    asyncio.run(scenario())
