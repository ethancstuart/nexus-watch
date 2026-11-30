"""Fail-closed HTTP boundary; no feed, curated-file or DB I/O before auth."""
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler
import json
import os


class CronHandler(BaseHTTPRequestHandler):
    feeds = ()

    def respond(self, status, body):
        payload = json.dumps(body).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        secret = os.environ.get('CRON_SECRET')
        if not secret:
            self.respond(500, {'error': 'cron_secret_not_configured'})
            return
        header = self.headers.get('Authorization', '')
        expected = ('Bearer ' + secret).encode('utf-8')
        # Fixed-size digest comparison accepts arbitrary Unicode header strings
        # without raising, and never uses an ordinary secret comparison.
        if not hmac.compare_digest(hashlib.sha256(header.encode('utf-8')).digest(), hashlib.sha256(expected).digest()):
            self.respond(401, {'error': 'unauthorized'})
            return
        from .worker import run
        from .db import BusyError
        try:
            result = run(self.feeds)
        except BusyError:
            self.respond(503, {'error': 'edition_busy'})
            return
        except Exception:
            self.respond(500, {'error': 'edition_failed'})
            return
        self.respond(200, result)
