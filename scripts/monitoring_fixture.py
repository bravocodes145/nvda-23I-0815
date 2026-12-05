"""Loopback-only instructor fixture for a separate Compose monitoring drill."""
import csv
import json
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


with Path('/data/nvda.csv').open() as source:
    bars = [{key: value if key == 'date' else int(value) if key == 'volume' else float(value)
             for key, value in row.items()} for row in csv.DictReader(source)][-100:]
last = bars[-1]
corrected = last | {'date': '2018-02-08'}
deadlines = {}
receipts = {}


class Fixture(BaseHTTPRequestHandler):
    def reply(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get('Authorization') != 'Bearer drill-token':
            return self.reply(401, {})
        repaired = Path('/tmp/nvda-repair').exists()
        event = 'repaired' if repaired else 'invalid'
        as_of = corrected['date'] if repaired else last['date']
        identity = {'session_id': 'isolated-monitoring-drill', 'event_id': event, 'as_of': as_of}
        if self.path == '/v1/session':
            deadline = deadlines.setdefault(event, datetime.now(timezone.utc) + timedelta(minutes=4))
            return self.reply(200, identity | {'phase': 'OPEN', 'mode': 'REPLAY', 'symbol': 'NVDA',
                'next_session': '2018-02-09' if repaired else corrected['date'], 'deadline_utc': deadline.isoformat(),
                'poll_seconds': 1})
        if self.path.startswith('/v1/bars?'):
            rows = bars + [corrected] if repaired else bars[:-1] + [last | {'volume': -1}]
            return self.reply(200, identity | {'bars': rows})
        self.reply(404, {})

    def do_POST(self):
        if self.headers.get('Authorization') != 'Bearer drill-token':
            return self.reply(401, {})
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        key = self.path, payload.get('evidence_id') or payload['event_id']
        if key in receipts and payload != receipts[key][0]:
            return self.reply(409, {})
        code = 200 if key in receipts else 201
        _, receipt = receipts.setdefault(key, (payload, {'status': 'ACCEPTED', 'receipt_id': 'LOCAL_DRILL_' + key[1],
            'accepted_at': datetime.now(timezone.utc).isoformat()}))
        self.reply(code, receipt)


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 18765), Fixture).serve_forever()
