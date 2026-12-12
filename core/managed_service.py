"""Project-owned foreground GUI host with stable named profiles and safe restart."""
import argparse
from contextlib import ExitStack
import functools
import http.server
import json
import os
from pathlib import Path
import secrets
import threading
import uuid

from core.managed_lifecycle import (ROOT, PROJECT, IDENTITY_FIELDS, identifier, normal,
    profile, runtime, file_lock, atomic_json, process_identity, stop_record,
    stop_previous, remove_owned)


def instance_directory(instance):
    return runtime(instance)


def arguments(stopping=False):
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--instance', required=stopping, default=None, help='Run ID; generated for direct foreground starts')
    parser.add_argument('--service', choices=['gui', 'preview'])
    parser.add_argument('--name', default=None, help='Stable logical profile name; default main for GUI, preview for offline')
    parser.add_argument('--preview', action='store_true', help='Compatibility alias for --service preview')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Port must be between 1024 and 65535')
    if args.preview and args.service == 'gui': parser.error('--preview conflicts with --service gui')
    args.service = args.service or ('preview' if args.preview else 'gui')
    args.preview = args.service == 'preview'
    args.name = args.name or ('preview' if args.preview else 'main')
    args.instance = args.instance or ('direct-' + uuid.uuid4().hex)
    identifier(args.instance); identifier(args.name)
    return args


def stop():
    args = arguments(stopping=True)
    record = runtime(args.instance) / 'control.json'
    directory = profile(args.service, args.name)
    with file_lock(directory / 'restart.lock', timeout=0):
        state = json.loads(record.read_text('utf-8'))
        stop_record(state, args.service, args.name, args.instance, args.port)
        remove_owned(directory / 'active.json', state['token'])
        remove_owned(record, state['token'])


def create_server(args, state, ready, context):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, fmt, *values):
            pass

        def authorized(self):
            return self.headers.get('Authorization') == 'Bearer ' + state['token']

        def do_GET(self):
            if self.path.startswith('/obs/'):
                api = context.get('api')
                source = getattr(api._capture, '_obs', None) if api else None
                if not source or not source.handle(self):
                    self.send_error(404)
            elif self.path == '/_portkeeper/status':
                self.reply(200, {'instance': args.instance, 'name': args.name,
                    'service': args.service, 'ready': ready.is_set(), 'preview': args.preview})
            elif self.path == '/_portkeeper/identity':
                self.reply(200, state) if self.authorized() else self.reply(403, {'ok': False})
            elif not self.path.startswith('/_portkeeper/'):
                super().do_GET()
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != '/_portkeeper/stop' or not self.authorized():
                self.reply(403, {'ok': False}); return
            api = context.get('api')
            if not api or not ready.is_set():
                self.reply(503, {'ok': False, 'error': 'GUI not ready; retry later'}); return
            editor = api._workshop.window
            if editor is not None and editor.evaluate_js("typeof dirty!=='undefined' && dirty"):
                self.reply(409, {'ok': False, 'error': 'Save or close the theme workshop first'}); return
            self.reply(200, {'ok': True})
            threading.Thread(target=api._window.destroy, daemon=True).start()

        def reply(self, status, value):
            data = json.dumps(value).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data)

        def translate_path(self, path):
            target = Path(super().translate_path(path)).resolve()
            if not target.is_relative_to((ROOT / 'web').resolve()):
                return str(ROOT / 'web' / '__forbidden__')
            return str(target)

        def list_directory(self, path):
            self.send_error(403); return None

    server = http.server.ThreadingHTTPServer(('127.0.0.1', args.port),
        functools.partial(Handler, directory=str(ROOT / 'web')))
    server.daemon_threads = True
    return server


def start():
    args = arguments()
    directory = profile(args.service, args.name)
    run_directory = runtime(args.instance)
    run_directory.mkdir(parents=True, exist_ok=True)
    ready = threading.Event(); context = {}
    state = dict(project=PROJECT, root=normal(ROOT), service=args.service, name=args.name,
        instance=args.instance, port=args.port, token=secrets.token_urlsafe(32), **process_identity(os.getpid()))
    with ExitStack() as resources:
        with file_lock(directory / 'restart.lock'):
            # Serialize the entire lookup -> identity check -> stop -> wait -> bind -> record sequence.
            stop_previous(directory, args.service, args.name)
            resources.enter_context(file_lock(directory / 'running.lock', timeout=0))
            # A reused run ID must never overwrite another live instance's control record.
            record = run_directory / 'control.json'
            if record.exists():
                raise RuntimeError('Run ID already has a control record; refusing overwrite')
            server = create_server(args, state, ready, context)  # exact bind; no fallback
            resources.callback(server.server_close)
            atomic_json(record, state)
            # Retain identity after normal exit so the next start can verify late
            # WebView descendants and stale ownership before reclaiming this profile.
            atomic_json(directory / 'active.json', state)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            resources.callback(server.shutdown)
        print(f'Bound GUI resource/control port {args.port}; service={args.service}; name={args.name}; instance={args.instance}', flush=True)
        os.environ['BILI_SONGDESK_DATA_DIR'] = str(directory / 'data')
        (directory / 'data').mkdir(exist_ok=True)
        os.environ['BILI_SONGDESK_WEB_URL'] = f'http://127.0.0.1:{args.port}'
        try:
            run_gui(args, directory, context, ready)
        finally:
            ready.clear()
            print('GUI instance stopped: ' + args.instance, flush=True)


def run_gui(args, directory, context, ready):
    from core.engine import Engine
    from main_gui import Api, main
    engine = Engine()
    if args.preview:
        class PreviewPlayer:
            async def status(self): return {'ready': False, 'message': 'Offline preview: player disabled'}
            async def playlist(self): return {'items': [], 'current': None, 'playing': False}
            def __getattr__(self, name):
                async def disabled(*a, **kw): raise ValueError('Offline preview: operation disabled')
                return disabled
        engine.player = PreviewPlayer()
        engine.start = lambda: engine.bus.emit('login', phase='guest')
    class ManagedApi(Api):
        def frontend_ready(self):
            result = True if args.preview else super().frontend_ready()
            ready.set()
            print('GUI frontend bridge ready', flush=True)
            return result
        def start_listen(self):
            if args.preview: raise ValueError('Offline preview: login disabled')
            return super().start_listen()
        def switch_account(self):
            if args.preview: raise ValueError('Offline preview: login disabled')
            return super().switch_account()
        def launch_player(self):
            raise ValueError('Managed GUI does not launch external players; use the normal launcher to start NetEase control mode first')
        def check_update(self):
            if args.preview: return self._updater.snapshot()
            return super().check_update()
    api = ManagedApi(engine, theme_root=directory / 'themes')
    context['api'] = api
    main(engine=engine, api=api, storage_path=str(directory / 'webview'))
