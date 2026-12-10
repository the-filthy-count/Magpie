import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

DEFAULT_FILTERS=dict(enabled=False,min_size=0,max_size=0,min_duration=0,max_duration=0,qualities=[],orientations=[],include_unknown=True,probe_metadata=True,verify_after_download=False)

DEFAULTS = dict(file_filters=DEFAULT_FILTERS,concurrency=2, retries=3, timeout=30, rate_limit=0, theme='dark',
                retention_days=90, organisation='organised', filename='', directory=[], advanced={}, video_quality='best', video_format='best', playlist='all',
                media_filter='all', extensions=[], max_files=0, max_file_size=0, subtitles='off',
                subtitle_languages=['en'], schedule_enabled=False, schedule_start='00:00', schedule_end='00:00',
                resume_interrupted=False, site_rules=[], publish_when_complete=True, in_progress_path='',
                extract_archives=False, delete_archives=True, archive_max_bytes=107374182400, archive_max_files=10000, archive_timeout=3600)

class Store:
    def __init__(self, path):
        self.path = str(path)
        self.lock = threading.RLock()
        with self.db() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS destinations (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
              description TEXT NOT NULL DEFAULT '', icon TEXT NOT NULL DEFAULT 'folder',
              is_default INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS jobs (
              seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
              url TEXT NOT NULL, website TEXT NOT NULL, destination_id TEXT NOT NULL,
              destination_name TEXT NOT NULL, destination_path TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'queued', created_at TEXT NOT NULL,
              started_at TEXT, completed_at TEXT, files INTEGER NOT NULL DEFAULT 0,
              skipped INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0,
              speed REAL, current_filename TEXT, file_bytes INTEGER, file_total INTEGER,
              error TEXT, attempts INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, seq);
            CREATE TABLE IF NOT EXISTS download_previews (
              id TEXT PRIMARY KEY, owner TEXT NOT NULL, fingerprint TEXT NOT NULL,
              expires REAL NOT NULL, files TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
              token TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires REAL NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS api_tokens (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, digest TEXT UNIQUE NOT NULL,
              created_at TEXT NOT NULL, expires_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS cookies (
              id TEXT PRIMARY KEY, website TEXT UNIQUE NOT NULL, updated_at TEXT NOT NULL);
            ''')
            if 'total_files' not in {row[1] for row in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN total_files INTEGER')
            columns={row[1] for row in db.execute('PRAGMA table_info(jobs)')}
            for name in ('engine', 'engine_extractor'):
                if name not in columns:
                    db.execute(f'ALTER TABLE jobs ADD COLUMN {name} TEXT')
            Path(self.path).chmod(0o600)
            for name in ('extracted_files','extracted_bytes'):
                if name not in columns:
                    db.execute(f'ALTER TABLE jobs ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0')
            if 'file_filters' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN file_filters TEXT')
            if 'filtered_files' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN filtered_files INTEGER NOT NULL DEFAULT 0')
            if 'selected_files' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN selected_files TEXT')
            if 'archive_options' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN archive_options TEXT')
            if 'cleanup_pending' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN cleanup_pending INTEGER NOT NULL DEFAULT 0')
            if 'download_password' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN download_password TEXT')
            if 'previously_downloaded' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN previously_downloaded INTEGER NOT NULL DEFAULT 0')
                db.execute('UPDATE jobs SET previously_downloaded=skipped,skipped=0')
            if 'finish_available' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN finish_available INTEGER NOT NULL DEFAULT 0')
            db.execute("UPDATE jobs SET status='partially_complete' WHERE status='completed' AND finish_available=1")
            if 'filename_baseline' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN filename_baseline TEXT')
            if 'phase' not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN phase TEXT NOT NULL DEFAULT 'downloading'")
            if 'staging_path' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN staging_path TEXT')
            if 'custom_fields' not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN custom_fields TEXT NOT NULL DEFAULT '{}'")
            if 'filename_position' not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN filename_position TEXT NOT NULL DEFAULT 'start'")
            for table in ('destinations','jobs'):
                if 'archive_id' not in {row[1] for row in db.execute(f'PRAGMA table_info({table})')}:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN archive_id TEXT')
            if 'organisation' not in {row[1] for row in db.execute('PRAGMA table_info(destinations)')}:
                db.execute("ALTER TABLE destinations ADD COLUMN organisation TEXT NOT NULL DEFAULT 'inherit'")
            if 'organisation_override' not in {row[1] for row in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN organisation_override TEXT')
            existing=db.execute("SELECT value FROM kv WHERE key='settings'").fetchone()
            if existing:
                db.execute("UPDATE kv SET value=? WHERE key='settings'", (json.dumps({**DEFAULTS, **json.loads(existing[0])}),))
            if not db.execute("SELECT 1 FROM kv WHERE key='settings'").fetchone():
                db.execute('INSERT INTO kv VALUES (?,?)', ('settings', json.dumps(DEFAULTS)))
    @contextmanager
    def db(self):
        with self.lock:
            con = sqlite3.connect(self.path, timeout=15)
            con.row_factory = sqlite3.Row
            try:
                yield con
                con.commit()
            except BaseException:
                con.rollback()
                raise
            finally:
                con.close()
    def all(self, sql, args=()):
        with self.db() as db:
            return [dict(row) for row in db.execute(sql, args)]
    def one(self, sql, args=()):
        rows = self.all(sql, args)
        return rows[0] if rows else None
    def execute(self, sql, args=()):
        with self.db() as db:
            return db.execute(sql, args).rowcount
    def get(self, key, default=None):
        row = self.one('SELECT value FROM kv WHERE key=?', (key,))
        return json.loads(row['value']) if row else default
    def set(self, key, value):
        self.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (key, json.dumps(value)))
