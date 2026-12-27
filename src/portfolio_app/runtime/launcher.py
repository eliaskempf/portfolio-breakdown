"""Local process lifecycle, authenticated instance discovery and shutdown."""
from contextlib import contextmanager, ExitStack
from hashlib import sha256
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from urllib.request import Request, urlopen
from typing import Callable, ContextManager, Protocol

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.locking import write_lock
from portfolio_app.settings import state_path


class Presentation(Protocol):
    """Optional local presentation; normal browser launches do not import a GUI."""

    def prepare(self) -> None: ...
    def child(self, command: list[str]) -> ContextManager[subprocess.Popen]: ...
    def focus(self) -> None: ...
    def run(self, url: str, stopped: threading.Event,
            monitor: Callable[[Callable[[], None]], int]) -> int: ...


def app_command() -> list[str]:
    if getattr(sys, 'frozen', False):
        executable = Path(sys.executable)
        if sys.platform == 'win32' and executable.stem == 'Portfolio Breakdown':
            # Windowed bootloaders discard stdio even when the parent supplies
            # handles. Run the console companion hidden with explicit log handles.
            executable = executable.with_name('portfolio-app.exe')
        return [str(executable)]
    executable = Path(sys.executable)
    if sys.platform == 'win32' and executable.name.lower() == 'pythonw.exe':
        executable = executable.with_name('python.exe')
    return [str(executable), '-m', 'portfolio_app.app']


def session_files(directory: Path) -> tuple[Path, Path]:
    key = sha256(os.path.normcase(str(directory.resolve())).encode()).hexdigest()[:24]
    root = state_path() / 'sessions'
    root.mkdir(parents=True, exist_ok=True)
    return root / f'{key}.lock', root / f'{key}.json'


def request_instance(directory: Path, action: str = 'status', *, payload: dict | None = None) -> dict | None:
    _, record = session_files(directory)
    try:
        info = json.loads(record.read_text(encoding='utf-8'))
        request = Request(f'http://127.0.0.1:{int(info["control_port"])}/{action}',
                          headers={'Authorization': 'Bearer ' + info['token']},
                          data=json.dumps(payload).encode() if payload is not None else None,
                          method='POST' if action in {'stop', 'focus', 'activate', 'manage', 'update'} else 'GET')
        with urlopen(request, timeout=60 if action in {'activate', 'manage', 'update'} else 2) as response:
            result = json.load(response)
        return result if result.get('instance') == info['token'] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def stop_instance(directory: Path) -> bool:
    if request_instance(directory, 'stop') is None:
        return False
    lease, _ = session_files(directory)
    for _ in range(200):
        if request_instance(directory) is None:
            try:
                # The control endpoint closes before the child finishes exiting.
                # Recovery and restart are safe only after the lifetime lease ends.
                with write_lock(lease, blocking=False):
                    return True
            except (BlockingIOError, PermissionError):
                pass
        time.sleep(.1)
    raise DataError('The application did not stop in time. Check its launcher window or private log.')


def choose_port(explicit: int | None) -> int:
    for port in ([explicit] if explicit is not None else [8501, 0]):
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', port))
                return sock.getsockname()[1]
            except OSError:
                if explicit is not None:
                    raise DataError(f'Port {port} is occupied. Choose another --server.port.') from None
    raise DataError('No available local port.')


def ready(url: str) -> bool:
    try:
        with urlopen(url + '/_stcore/health', timeout=.5) as response:
            return response.status == 200
    except OSError:
        return False


@contextmanager
def instance(directory: Path, url: str, stopped: threading.Event, *, demo: bool, focus: Callable[[], None] | None = None, activation=None, update=None):
    token = secrets.token_urlsafe(32)
    # Reject new work once shutdown is accepted, while its reply is in flight.
    shutdown_accepted = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self):
            if not secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                self.send_error(403)
                return
            actions = {('GET', '/status'), ('POST', '/stop')}
            if activation is not None:
                actions.update({('POST', '/activate'), ('POST', '/manage')})
            if focus is not None:
                actions.add(('POST', '/focus'))
            if update is not None:
                actions.add(('POST', '/update'))
            if (self.command, self.path) not in actions:
                self.send_error(404)
                return
            if self.path == '/focus':
                focus()
            error = ''
            if self.path == '/update':
                try:
                    if stopped.is_set() or shutdown_accepted.is_set():
                        raise DataError('The application is already stopping.')
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 256:
                        raise DataError('Invalid update request size.')
                    raw = json.loads(self.rfile.read(length))
                    if not isinstance(raw, dict) or set(raw) != {'tag'}:
                        raise DataError('Invalid update request.')
                    update(raw['tag'])
                except DataError as exc:
                    error = str(exc)
                except (HTTPException, OSError, ValueError, TypeError):
                    error = 'Could not verify the update. Retry or use View release.'
            if self.path in {'/activate', '/manage'}:
                try:
                    if stopped.is_set() or shutdown_accepted.is_set():
                        raise DataError('The application is stopping. Relaunch before switching.')
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 4 * 1024**2:
                        raise DataError('Invalid activation request size.')
                    raw = json.loads(self.rfile.read(length))
                    if type(raw['generation']) is not int:
                        raise ValueError
                    if self.path == '/manage':
                        activation.manage(raw['action'], raw['generation'], key=raw.get('key'), name=raw.get('name'))
                    elif isinstance(raw['digests'], dict):
                        activation.activate(Path(raw['directory']), raw['generation'], raw['digests'])
                    else:
                        raise ValueError
                except (DataError, OSError, ValueError, KeyError, TypeError) as exc:
                    error = str(exc) or 'Invalid activation request.'
            shutting_down = self.path == '/stop' or (self.path == '/update' and not error)
            if shutting_down:
                shutdown_accepted.set()
            try:
                self.reply(error, shutting_down)
            finally:
                # The supervisor can exit as soon as this is set, even if the
                # daemon request thread has not returned. Also stop on disconnect.
                if shutting_down:
                    stopped.set()

        def reply(self, error, shutting_down):
            result = dict(instance=token, url=url, ready=not shutting_down and ready(url), demo=demo,
                          presentation='window' if focus is not None else 'browser')
            if activation is not None:
                result.update(workspace=activation.status(), error=error)
            elif self.path == '/update':
                result['error'] = error
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = respond
        do_POST = respond

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    records = []
    def register(directory):
        _, record = session_files(directory)
        if record in records:
            return False
        temporary = record.with_suffix('.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as handle:
                if os.name != 'nt':
                    os.chmod(temporary, 0o600)
                json.dump(dict(control_port=server.server_port, token=token), handle)
            temporary.replace(record)
            records.append(record)
        finally:
            temporary.unlink(missing_ok=True)
        return True
    def unregister(directory):
        _, record = session_files(directory)
        if record in records:
            record.unlink(missing_ok=True)
            records.remove(record)
    try:
        register(directory)
        if activation is not None:
            register(activation.current.directory)
            activation.register = register
            activation.unregister = unregister
        yield
    finally:
        if activation is not None:
            activation.stop()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        for record in records:
            record.unlink(missing_ok=True)


@contextmanager
def owned_child(command: list[str]):
    """Keep cleanup and waiting inside the workspace lease."""
    options = dict(creationflags=subprocess.CREATE_NO_WINDOW) if os.name == 'nt' else {}
    child = subprocess.Popen(command, **options)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)


def monitor_server(child, url: str, stopped: threading.Event, on_ready: Callable[[], None]) -> int:
    deadline = time.monotonic() + 60
    while not stopped.is_set():
        if child.poll() is not None:
            raise DataError(f'Application server exited with code {child.returncode}.')
        if ready(url):
            break
        if time.monotonic() >= deadline:
            raise DataError('Application server did not start within 60 seconds.')
        stopped.wait(.1)
    if stopped.is_set():
        return 0
    print(f'Portfolio Breakdown: {url}', flush=True)
    on_ready()
    while child.poll() is None and not stopped.wait(.2):
        pass
    if not stopped.is_set() and child.returncode:
        raise DataError(f'Application server exited with code {child.returncode}.')
    return child.returncode or 0


def run_server(command: list[str], directory: Path, *, port: int, browser: bool, demo: bool,
               presentation: Presentation | None = None, ignore_selection: bool = False) -> int:
    """Supervise only our own child; never kill a process based on a stale PID."""
    url = f'http://127.0.0.1:{port}'
    stopped = threading.Event()
    from portfolio_app.runtime.windows_update import InstallerHandoff, installed_directory
    updater = InstallerHandoff() if installed_directory() is not None else None
    previous = signal.signal(signal.SIGTERM, lambda *args: stopped.set())
    try:
        from portfolio_app.workspace.workspace_activation import WorkspaceActivation
        with WorkspaceActivation(directory, ignore_selection=ignore_selection) as activation, ExitStack() as children:
            child_context = presentation.child(command) if presentation else owned_child(command)
            child = children.enter_context(child_context)
            with instance(directory, url, stopped, demo=demo,
                          focus=presentation.focus if presentation else None, activation=activation,
                          update=updater.request if updater else None):
                def monitor(on_ready):
                    return monitor_server(child, url, stopped, on_ready)
                if presentation:
                    result = presentation.run(url, stopped, monitor)
                else:
                    def show_browser():
                        if browser:
                            from portfolio_app.runtime.desktop import open_browser
                            open_browser(url)
                    result = monitor(show_browser)
        # Only hand off after successful server/job cleanup. Launching from the
        # Streamlit child would make the installer part of the job being killed.
        if updater is not None:
            updater.launch()
        return result
    finally:
        signal.signal(signal.SIGTERM, previous)


def open_existing(directory: Path, *, demo: bool, browser: bool, focus: bool = False) -> bool:
    info = request_instance(directory)
    if not info:
        return False
    if info['demo'] != demo:
        raise DataError('This workspace is already running in another mode. Stop it before changing modes.')
    if focus and info.get('presentation') == 'window':
        if request_instance(directory, 'focus') is None:
            raise DataError('The existing window could not be focused. Retry after it finishes closing.')
    elif browser:
        from portfolio_app.runtime.desktop import open_browser
        open_browser(info['url'])
    print(f'Already running: {info["url"]}')
    return True


def start_desktop(arguments: list[str], directory: Path, *, demo: bool, browser: bool) -> None:
    if open_existing(directory, demo=demo, browser=browser):
        return
    log = state_path() / 'launcher.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    options = dict(start_new_session=True) if os.name != 'nt' else dict(creationflags=subprocess.CREATE_NO_WINDOW)
    with log.open('a', encoding='utf-8') as output:
        command = app_command() + [arg for arg in arguments if arg != '--desktop'] + ['--foreground', '--no-browser']
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=output, **options)
    deadline = time.monotonic() + 70
    while time.monotonic() < deadline:
        info = request_instance(directory)
        if info and info['ready']:
            if info['demo'] != demo:
                raise DataError('Another launch selected a different workspace mode.')
            if browser:
                from portfolio_app.runtime.desktop import open_browser
                open_browser(info['url'])
            print(info['url'])
            return
        if child.poll() is not None:
            raise DataError(f'Application could not start. See {log}')
        time.sleep(.2)
    raise DataError(f'Application startup timed out. See {log}')


@contextmanager
def workspace_lease(directory: Path):
    lease, _ = session_files(directory)
    with ExitStack() as stack:
        try:
            stack.enter_context(write_lock(lease, blocking=False))
        except (BlockingIOError, PermissionError) as exc:
            raise DataError('This workspace is already starting or in use. Retry after it finishes starting.') from exc
        yield


@contextmanager
def presentation_workspace(directory: Path, *, demo: bool, browser: bool, timeout: float = 5):
    """One lease winner; losing window launches discover/focus it, never spawn."""
    deadline = time.monotonic() + timeout
    with ExitStack() as stack:
        while True:
            if open_existing(directory, demo=demo, browser=browser, focus=True):
                yield False
                return
            try:
                stack.enter_context(workspace_lease(directory))
                break
            except DataError:
                if time.monotonic() >= deadline:
                    raise DataError('This workspace is still starting or closing. Retry shortly.') from None
                time.sleep(.1)
        yield True
