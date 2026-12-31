"""Isolated Streamlit script for browser tests with injected synthetic inputs."""
from contextlib import contextmanager
import inspect
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

from browser_runtime import start_server


@contextmanager
def synthetic_view(tmp_path, render):
    app = tmp_path / 'synthetic_app.py'
    app.write_text(inspect.getsource(render) + f'\n{render.__name__}()\n', encoding='utf-8')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    process = start_server([sys.executable, '-m', 'streamlit', 'run', str(app), '--server.address=127.0.0.1',
                            f'--server.port={port}', '--server.headless=true', '--server.fileWatcherType=none',
                            '--browser.gatherUsageStats=false'], cwd=tmp_path, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,
                           env=dict(os.environ, PORTFOLIO_STATE_DIR=str(tmp_path / 'state')))
    try:
        for _ in range(120):
            assert process.poll() is None
            try:
                with urlopen(url + '/_stcore/health', timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError('Synthetic view failed to start')
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)
