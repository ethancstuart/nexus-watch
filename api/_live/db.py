"""Small pg8000 DB-API layer. Connections are opened only after cron auth."""
from contextlib import contextmanager
import gzip
import json
import os
import ssl
from urllib.parse import unquote, urlsplit

MAX_RAW_BYTES = 16 * 1024 * 1024
MAX_GZIP_BYTES = 2 * 1024 * 1024
MAX_EDITION_BYTES = 4_000_000  # Leave headroom below the serving function's limit.
LOCK_ID = 764103001


class BusyError(RuntimeError):
    pass


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def decode(value):
    return json.loads(value) if isinstance(value, str) else value


def pack_raw(raw):
    if raw is None or len(raw) > MAX_RAW_BYTES:
        return None
    packed = gzip.compress(raw, mtime=0)
    return packed if len(packed) <= MAX_GZIP_BYTES else None


def connect():
    # Lazy import keeps the standard-library test suite offline and importable
    # without installing a driver in the build seat's sandbox.
    import pg8000.dbapi
    url = urlsplit(os.environ.get('DATABASE_URL', ''))
    if url.scheme not in ('postgres', 'postgresql') or not url.hostname or not url.username or not url.path.strip('/'):
        raise ValueError('DATABASE_URL is missing or invalid')
    return pg8000.dbapi.connect(user=unquote(url.username), password=unquote(url.password or ''),
        host=url.hostname, port=url.port or 5432, database=unquote(url.path.lstrip('/')),
        ssl_context=ssl.create_default_context(), timeout=15)


class Database:
    def __init__(self, connection_factory=connect):
        self.connection_factory = connection_factory

    @contextmanager
    def transaction(self):
        conn = self.connection_factory()
        try:
            conn.autocommit = False
            cursor = conn.cursor()
            cursor.execute("SET LOCAL statement_timeout = '20s'")
            cursor.execute('SELECT pg_try_advisory_xact_lock(%s)', (LOCK_ID,))
            if not cursor.fetchone()[0]:
                raise BusyError('Another edition is being published')
            yield Transaction(cursor)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


class Transaction:
    def __init__(self, cursor):
        self.cursor = cursor

    def load_state(self):
        self.cursor.execute('SELECT issuer, issuer_id, body FROM live_state')
        return {'items': {issuer + '|' + issuer_id: decode(body)
                          for issuer, issuer_id, body in self.cursor.fetchall()}}

    def load_snapshots(self):
        self.cursor.execute('SELECT DISTINCT ON (adapter) snapshot FROM live_reads ORDER BY adapter, read_at DESC, id DESC')
        return [decode(row[0]) for row in self.cursor.fetchall()]

    def save_state(self, state):
        # This table belongs exclusively to the worker and the advisory lock
        # covers every cadence. Replace its bounded latest state in one txn.
        self.cursor.execute('DELETE FROM live_state')
        self.cursor.execute("""INSERT INTO live_state
            (issuer, issuer_id, adapter, fingerprint, version, first_seen, last_seen, status, body)
            SELECT value->'item'->>'issuer', value->'item'->>'issuer_id',
                   value->>'adapter', value->>'fp', (value->>'rev')::integer,
                   (value->>'first_seen')::timestamptz, (value->>'last_seen')::timestamptz,
                   value->>'status', value
            FROM jsonb_array_elements(%s::jsonb)""", (encode(list(state['items'].values())),))

    def insert_read(self, outcome, snapshot):
        r = snapshot['report']
        self.cursor.execute('''INSERT INTO live_reads
            (adapter, read_at, http_status, sha256, bytes, health, note, raw_gzip, snapshot)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)''',
            (r['adapter'], r['read_at'], outcome.get('http_status'), r['sha256'], r['bytes'],
             r['health'], r.get('note'), pack_raw(outcome.get('raw')), encode(snapshot)))

    def insert_edition(self, body):
        encoded = encode(body)
        size = len(encoded.encode('utf-8'))
        if size > MAX_EDITION_BYTES:
            raise ValueError('Edition exceeds public response size budget')
        self.cursor.execute('''INSERT INTO live_editions (edition_id, contract, body, size_bytes)
            VALUES (%s, %s, %s::jsonb, %s)''',
            (body['meta']['edition_id'], body['meta']['contract'], encoded, size))

    def retain(self):
        self.cursor.execute('SELECT live_prune_history()')
