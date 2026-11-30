import asyncio
from app.database.store import Store
from app.downloads.queue import Queue,now

def insert(store,ident,status='queued'):
    store.execute('INSERT INTO jobs (id,url,website,destination_id,destination_name,destination_path,status,created_at) VALUES (?,?,?,?,?,?,?,?)',(ident,'https://example.com','example.com','dest','Pictures','/downloads',status,now()))
def test_fifo_concurrency_and_recovery(tmp_path):
    async def scenario():
        store=Store(tmp_path/'db.sqlite3')
        settings=store.get('settings');settings['concurrency']=2;store.set('settings',settings)
        for i in range(5):insert(store,str(i))
        insert(store,'interrupted','downloading')
        q=Queue(store,{'dir':tmp_path});started=[];running=0;peak=0
        async def execute(row,settings):
            nonlocal running,peak
            started.append(row['id']);running+=1;peak=max(peak,running)
            await asyncio.sleep(.15);running-=1
            store.execute("UPDATE jobs SET status='completed' WHERE id=?",(row['id'],))
        q.execute=execute
        await q.start()
        try:
            async def finished():
                while store.one("SELECT COUNT(*) AS count FROM jobs WHERE status='completed'")['count'] < 5:
                    await asyncio.sleep(.02)
            await asyncio.wait_for(finished(), 5)
        finally:
            await q.stop()
        assert started==['0','1','2','3','4'];assert peak==2
        assert store.one("SELECT status FROM jobs WHERE id='interrupted'")['status']=='interrupted'
    asyncio.run(scenario())
def test_process_group_cancellation():
    import sys
    from app.downloads.queue import terminate
    async def scenario():
        p=await asyncio.create_subprocess_exec(sys.executable,'-c','import time;time.sleep(60)',start_new_session=True)
        await terminate(p)
        assert p.returncode is not None
    asyncio.run(scenario())

def test_running_cancellation_timeout_and_shutdown(tmp_path,monkeypatch):
    import sys
    original=asyncio.create_subprocess_exec
    async def fake_engine(*args,**kwargs):
        # Real child process with controlled work; production lifecycle management.
        return await original(sys.executable,'-c',"import json,sys,time;sys.stdin.readline();print(json.dumps({'files':1,'bytes':14}),flush=True);time.sleep(30)",**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',fake_engine)
    async def scenario(mode):
        base=tmp_path/mode;base.mkdir();root=base/'media';root.mkdir()
        store=Store(base/'db.sqlite3');insert(store,'test')
        store.execute('UPDATE jobs SET destination_path=?',(str(root),))
        q=Queue(store,{'dir':base,'roots':[root],'job_timeout':.1 if mode=='timeout' else 60})
        await q.start()
        for _ in range(100):
            if store.one('SELECT files FROM jobs')['files']:break
            await asyncio.sleep(.02)
        assert store.one('SELECT files FROM jobs')['files']==1
        if mode=='cancel':store.execute('UPDATE jobs SET cancel_requested=1')
        if mode=='shutdown':await q.stop()
        else:
            for _ in range(100):
                if store.one('SELECT status FROM jobs')['status']!='downloading':break
                await asyncio.sleep(.02)
            await q.stop()
        status=store.one('SELECT status FROM jobs')['status']
        assert status=={'cancel':'cancelled','timeout':'failed','shutdown':'interrupted'}[mode]
        assert not q.active
    for mode in ('cancel','timeout','shutdown'):asyncio.run(scenario(mode))


def test_finish_available_uses_worker_and_publication_handshake(tmp_path):
    async def scenario():
        destination=tmp_path/'media';destination.mkdir()
        stage=tmp_path/'in-progress/job';stage.mkdir(parents=True)
        (stage/'good.jpg').write_bytes(b'complete')
        (stage/'missing.mp4.part').write_bytes(b'unfinished')
        store=Store(tmp_path/'db.sqlite3');insert(store,'job','downloading')
        store.execute("UPDATE jobs SET destination_path=?,staging_path=?,finish_available=1,total_files=2,files=1 WHERE id='job'",(str(destination),str(stage)))
        queue=Queue(store,{'dir':tmp_path,'roots':[tmp_path],'job_timeout':30})
        await queue.execute(store.one("SELECT * FROM jobs WHERE id='job'"),store.get('settings'))
        row=store.one("SELECT * FROM jobs WHERE id='job'")
        assert row['status']=='partially_complete',row['error']
        assert row['phase']=='incomplete' and row['finish_available']==1
        assert row['skipped']==1 and row['previously_downloaded']==0
        assert 'Partially complete' in row['error']
        assert (destination/'good.jpg').read_bytes()==b'complete'
        assert (stage/'missing.mp4.part').read_bytes()==b'unfinished'
        assert not (stage/'good.jpg').exists()
    asyncio.run(scenario())


def test_existing_partial_completions_are_migrated(tmp_path):
    path=tmp_path/'db.sqlite3';store=Store(path)
    insert(store,'partial','completed');insert(store,'full','completed')
    store.execute("UPDATE jobs SET finish_available=1 WHERE id='partial'")
    reopened=Store(path)
    assert reopened.one("SELECT status FROM jobs WHERE id='partial'")['status']=='partially_complete'
    assert reopened.one("SELECT status FROM jobs WHERE id='full'")['status']=='completed'


def test_existing_archive_skip_counts_are_migrated(tmp_path):
    import sqlite3
    path=tmp_path/'db.sqlite3';store=Store(path);insert(store,'old','failed')
    with sqlite3.connect(path) as db:
        db.execute('ALTER TABLE jobs DROP COLUMN previously_downloaded')
        db.execute('UPDATE jobs SET skipped=7')
    migrated=Store(path)
    row=migrated.one("SELECT * FROM jobs WHERE id='old'")
    assert row['previously_downloaded']==7 and row['skipped']==0
    assert Store(path).one("SELECT * FROM jobs WHERE id='old'")['previously_downloaded']==7


async def wait_until(predicate, timeout=5):
    async def poll():
        while not predicate():
            await asyncio.sleep(.01)
    await asyncio.wait_for(poll(),timeout)


def test_scheduler_recovers_error_and_applies_concurrency_change(tmp_path,monkeypatch):
    import sqlite3
    async def scenario():
        store=Store(tmp_path/'db.sqlite3')
        settings=store.get('settings');settings['concurrency']=1;store.set('settings',settings)
        for i in range(5):insert(store,str(i))
        q=Queue(store,{'dir':tmp_path,'scheduler_retry_delay':.01})
        started=[];release=asyncio.Event();original=store.get;failure=[False]
        def get(key,*args):
            if failure[0]:
                failure[0]=False
                raise sqlite3.OperationalError('fixture secret must not be logged')
            return original(key,*args)
        monkeypatch.setattr(store,'get',get)
        async def execute(row,settings):
            started.append(row['id'])
            await release.wait()
            store.execute("UPDATE jobs SET status='completed' WHERE id=?",(row['id'],))
        q.execute=execute
        await q.start()
        try:
            await wait_until(lambda:len(started)==1)
            settings['concurrency']=3;store.set('settings',settings);failure[0]=True
            await wait_until(lambda:len(started)==3)
            assert started==['0','1','2'] and len(q.active)==3
            assert not q.task.done() and q.scheduler_recoveries==1
            assert 'secret' not in q.scheduler_error
            release.set()
            await wait_until(lambda:store.one("SELECT COUNT(*) AS n FROM jobs WHERE status='completed'")['n']==5)
            assert started==['0','1','2','3','4']
        finally:
            release.set();await q.stop()
    asyncio.run(scenario())


def test_unexpected_worker_failure_releases_slot_and_is_retryable(tmp_path):
    async def scenario():
        store=Store(tmp_path/'db.sqlite3')
        settings=store.get('settings');settings['concurrency']=1;store.set('settings',settings)
        insert(store,'broken');insert(store,'next')
        q=Queue(store,{'dir':tmp_path});started=[]
        async def execute(row,settings):
            started.append(row['id'])
            if row['id']=='broken':raise RuntimeError('fixture')
            store.execute("UPDATE jobs SET status='completed' WHERE id=?",(row['id'],))
        q.execute=execute;await q.start()
        try:
            await wait_until(lambda:store.one("SELECT status FROM jobs WHERE id='next'")['status']=='completed')
            assert started==['broken','next']
            assert store.one("SELECT status FROM jobs WHERE id='broken'")['status']=='interrupted'
            assert not q.task.done()
        finally:await q.stop()
    asyncio.run(scenario())


def test_stall_ignores_repeated_counters_clears_speed_and_starts_next_job(tmp_path,monkeypatch):
    import sys
    original=asyncio.create_subprocess_exec
    processes=[]
    code="""
import json,sys,time
spec=json.loads(sys.stdin.readline())
from pathlib import Path
root=Path(spec['destination_path']);(root/'retained.mp4.part').write_bytes(b'partial')
if 'first' in spec['url']:
    while True:
        print(json.dumps(dict(file_bytes=10,file_total=100,bytes=10,speed=123)),flush=True)
        time.sleep(.03)
else:
    print(json.dumps(dict(files=1,bytes=1)),flush=True)
"""
    async def engine(*args,**kwargs):
        p=await original(sys.executable,'-c',code,**kwargs);processes.append(p);return p
    monkeypatch.setattr(asyncio,'create_subprocess_exec',engine)
    async def scenario():
        root=tmp_path/'media';root.mkdir();store=Store(tmp_path/'db.sqlite3')
        settings=store.get('settings');settings['concurrency']=1;store.set('settings',settings)
        insert(store,'first');insert(store,'next')
        store.execute("UPDATE jobs SET destination_path=?,url='https://example.com/'||id",(str(root),))
        q=Queue(store,{'dir':tmp_path,'roots':[root],'job_timeout':10,'stall_timeout':.7,'speed_stale_after':.1})
        await q.start()
        try:
            await wait_until(lambda:store.one("SELECT file_bytes FROM jobs WHERE id='first'")['file_bytes']==10)
            await wait_until(lambda:store.one("SELECT speed FROM jobs WHERE id='first'")['speed'] is None)
            assert store.one("SELECT status FROM jobs WHERE id='first'")['status']=='downloading'
            await wait_until(lambda:store.one("SELECT status FROM jobs WHERE id='next'")['status']=='completed')
            row=store.one("SELECT * FROM jobs WHERE id='first'")
            assert row['status']=='failed' and 'stalled' in row['error']
            assert row['file_bytes']==10 and row['speed'] is None
            assert list(root.rglob('retained.mp4.part'))
            assert all(p.returncode is not None for p in processes)
        finally:await q.stop()
    asyncio.run(scenario())


def test_local_processing_is_not_mistaken_for_stalled_download(tmp_path,monkeypatch):
    import sys
    original=asyncio.create_subprocess_exec
    async def engine(*args,**kwargs):
        return await original(sys.executable,'-c',"import json,sys,time;sys.stdin.readline();print(json.dumps({'phase':'processing'}),flush=True);time.sleep(.7);print(json.dumps({'files':1}),flush=True)",**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',engine)
    async def scenario():
        root=tmp_path/'media';root.mkdir();store=Store(tmp_path/'db.sqlite3');insert(store,'job','downloading')
        store.execute('UPDATE jobs SET destination_path=?',(str(root),))
        q=Queue(store,{'dir':tmp_path,'roots':[root],'job_timeout':5,'stall_timeout':.3})
        await q.execute(store.one('SELECT * FROM jobs'),store.get('settings'))
        assert store.one('SELECT status FROM jobs')['status']=='completed'
    asyncio.run(scenario())


def test_orphan_helper_cannot_hold_queue_slot_after_parent_exit(tmp_path,monkeypatch):
    import sys
    original=asyncio.create_subprocess_exec
    code="""
import os,sys,signal,time
sys.stdin.readline()
if os.fork()==0:
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
    time.sleep(30)
else:
    sys.exit(0)
"""
    async def engine(*args,**kwargs):return await original(sys.executable,'-c',code,**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',engine)
    async def scenario():
        root=tmp_path/'media';root.mkdir();store=Store(tmp_path/'db.sqlite3');insert(store,'job','downloading')
        store.execute('UPDATE jobs SET destination_path=?',(str(root),))
        q=Queue(store,{'dir':tmp_path,'roots':[root],'job_timeout':5,'reader_exit_timeout':.1})
        await asyncio.wait_for(q.execute(store.one('SELECT * FROM jobs'),store.get('settings')),3)
        row=store.one('SELECT * FROM jobs')
        assert row['status']=='failed' and 'helper processes' in row['error']
    asyncio.run(scenario())


def test_failed_progress_reader_terminates_worker_instead_of_hanging(tmp_path,monkeypatch):
    import sys,sqlite3
    original=asyncio.create_subprocess_exec
    async def engine(*args,**kwargs):
        return await original(sys.executable,'-c',"import json,sys,time;sys.stdin.readline();print(json.dumps({'files':1}),flush=True);time.sleep(30)",**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',engine)
    async def scenario():
        root=tmp_path/'media';root.mkdir();store=Store(tmp_path/'db.sqlite3');insert(store,'job','downloading')
        store.execute('UPDATE jobs SET destination_path=?',(str(root),))
        execute=store.execute
        def fail_progress(sql,args=()):
            if sql.startswith('UPDATE jobs SET files='):
                raise sqlite3.OperationalError('sensitive fixture payload')
            return execute(sql,args)
        monkeypatch.setattr(store,'execute',fail_progress)
        q=Queue(store,{'dir':tmp_path,'roots':[root],'job_timeout':30,'stall_timeout':0})
        await asyncio.wait_for(q.execute(store.one('SELECT * FROM jobs'),store.get('settings')),3)
        row=store.one('SELECT * FROM jobs')
        assert row['status']=='failed' and 'Progress reporting stopped' in row['error']
        assert 'sensitive' not in row['error']
    asyncio.run(scenario())


def test_advancing_slow_transfer_is_not_stalled(tmp_path,monkeypatch):
    import sys
    original=asyncio.create_subprocess_exec
    code="""
import json,sys,time
sys.stdin.readline()
for size in range(1,11):
    print(json.dumps(dict(file_bytes=size,bytes=size,speed=10)),flush=True)
    time.sleep(.1)
print(json.dumps(dict(files=1)),flush=True)
"""
    async def engine(*args,**kwargs):return await original(sys.executable,'-c',code,**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',engine)
    async def scenario():
        root=tmp_path/'media';root.mkdir();store=Store(tmp_path/'db.sqlite3');insert(store,'job','downloading')
        store.execute('UPDATE jobs SET destination_path=?',(str(root),))
        q=Queue(store,{'dir':tmp_path,'roots':[root],'job_timeout':5,'stall_timeout':.4})
        await q.execute(store.one('SELECT * FROM jobs'),store.get('settings'))
        assert store.one('SELECT status FROM jobs')['status']=='completed'
    asyncio.run(scenario())


def test_archive_extraction_deadline_releases_worker(tmp_path,monkeypatch):
    import sys,time,json
    from types import SimpleNamespace
    import app.downloads.queue as queue_module
    original=asyncio.create_subprocess_exec
    offset=[0]
    monkeypatch.setattr(queue_module,'time',SimpleNamespace(monotonic=lambda:time.monotonic()+offset[0]))
    async def engine(*args,**kwargs):
        return await original(sys.executable,'-c',"import json,sys,time;sys.stdin.readline();print(json.dumps({'phase':'extracting'}),flush=True);time.sleep(120)",**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',engine)
    async def scenario():
        root=tmp_path/'media';root.mkdir();store=Store(tmp_path/'db.sqlite3');insert(store,'job','downloading')
        store.execute('UPDATE jobs SET destination_path=?,archive_options=?',(str(root),json.dumps({'extract_archives':True,'archive_timeout':60})))
        q=Queue(store,{'dir':tmp_path,'roots':[root],'job_timeout':86400,'stall_timeout':.1})
        task=asyncio.create_task(q.execute(store.one("SELECT * FROM jobs WHERE id='job'"),store.get('settings')))
        try:
            await wait_until(lambda:store.one("SELECT phase FROM jobs WHERE id='job'")['phase']=='extracting')
            offset[0]=61
            await asyncio.wait_for(task,5)
            row=store.one("SELECT * FROM jobs WHERE id='job'")
            assert row['status']=='failed' and 'extraction exceeded its time limit' in row['error']
        finally:
            if not task.done():q.stopping=True;await task
    asyncio.run(scenario())
