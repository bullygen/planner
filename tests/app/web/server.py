"""Private installed-wheel HTTP + existing worker for the bounded browser route."""

import argparse
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import uvicorn
from aps_app.adapters.web.api import create_app
from sqlalchemy import URL


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ['APS_DATABASE_URL'] = str(URL.create('sqlite', database=str((args.output / 'data/system/jobs.sqlite').absolute())))
    app = create_app(args.output / 'data', allow_insecure_lan=True, allowed_hosts=['127.0.0.1'], authentication_mode='password')
    app.state.auth.create_user('route-owner', 'bounded-browser-route-password', 'admin', bootstrap=True)
    app.state.auth.create_user('route-other', 'bounded-browser-route-password', 'viewer')
    worker = subprocess.Popen([sys.executable, '-I', '-c',
        'import sys; from aps_app.jobs.worker import run_worker; run_worker(sys.argv[1])', str(app.state.store.root)])
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(128)
        url = 'http://127.0.0.1:' + str(listener.getsockname()[1])
        (args.output / 'server.json').write_text(json.dumps({'url': url}) + '\n')
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        try:
            server.run(sockets=[listener])
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=5)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()


if __name__ == '__main__':
    main()
