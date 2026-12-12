"""本机只读 OBS 浏览器源；与小窗共用快照和偏好，不暴露账号或控制接口。"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import threading
from urllib.parse import urlsplit

from core.app_dir import get_app_dir, get_web_dir

ASSETS = {name: mime for name, mime in (
    ('capture.html', 'text/html; charset=utf-8'), ('capture.css', 'text/css; charset=utf-8'),
    ('capture.js', 'text/javascript; charset=utf-8'), ('icons.js', 'text/javascript; charset=utf-8'),
    ('theme-runtime.js', 'text/javascript; charset=utf-8'), ('theme-custom.css', 'text/css; charset=utf-8'),
    ('obs-link.js', 'text/javascript; charset=utf-8'), ('obs-source.css', 'text/css; charset=utf-8'))}


class ObsSource:
    def __init__(self, view, preferences, path=None, base=None):
        self._view = view
        self._preferences = preferences
        self.path = Path(path) if path else Path(get_app_dir()) / 'obs-source.json'
        self.base = base if base is not None else os.environ.get('BILI_SONGDESK_WEB_URL', '')
        self._lock = threading.RLock()
        self._server = None
        self._thread = None
        self._closed = False
        self._config = None

    def _load(self):
        if self._config is not None:
            return
        try:
            config = json.loads(self.path.read_text('utf-8'))
            token = config.get('token', '')
            if len(token) != 43 or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_' for c in token):
                raise ValueError('Invalid token')
            port = config.get('port', 0)
            if type(port) is not int or not 0 <= port <= 65535:
                raise ValueError('Invalid port')
            self._config = {'token': token, 'port': port}
        except (OSError, ValueError, TypeError, AttributeError):
            self._config = {'token': secrets.token_urlsafe(32), 'port': 0}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + '.tmp')
        temporary.write_text(json.dumps(self._config), encoding='utf-8')
        os.replace(temporary, self.path)

    def info(self):
        with self._lock:
            if self._closed:
                raise RuntimeError('直播歌单服务已关闭')
            self._load()
            if self.base:
                parsed = urlsplit(self.base)
                if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port:
                    raise ValueError('OBS 来源必须为本机地址')
                base = self.base.rstrip('/')
            else:
                if self._server is None:
                    source = self

                    class Handler(BaseHTTPRequestHandler):
                        def log_message(self, *args):
                            pass

                        def do_GET(self):
                            if not source.handle(self):
                                self.send_error(404)

                    # 首次由系统选空闲端口并保存，以后严格复用；冲突明确提示，不悄悄换链接。
                    try:
                        self._server = ThreadingHTTPServer(('127.0.0.1', self._config['port']), Handler)
                    except OSError as exc:
                        raise RuntimeError('OBS 歌单端口被占用，请关闭另一份点歌台后重试') from exc
                    self._server.daemon_threads = True
                    self._config['port'] = self._server.server_port
                    try:
                        self._save()
                    except Exception:
                        self._server.server_close()
                        self._server = None
                        raise
                    self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
                    self._thread.start()
                base = f'http://127.0.0.1:{self._config["port"]}'
            self._save()
            return {'url': f'{base}/obs/{self._config["token"]}/capture.html?obs=1',
                    'width': 420, 'height': 620}

    def handle(self, handler):
        """返回是否属于 OBS 路由；只有持有链接的本机浏览器能读取白名单资源。"""
        path = urlsplit(handler.path).path
        if not path.startswith('/obs/'):
            return False
        with self._lock:
            self._load()
            prefix = f'/obs/{self._config["token"]}/'
            active = not self._closed
        host = handler.headers.get('Host', '')
        expected = f'127.0.0.1:{handler.server.server_port}'
        origin = handler.headers.get('Origin')
        if not active or host != expected or (origin and origin != 'http://' + expected) or not path.startswith(prefix):
            handler.send_error(403)
            return True
        name = path[len(prefix):]
        if name == 'state.json':
            try:
                view = self._view()
                snapshot = view.get('snapshot')
                if snapshot:
                    snapshot = {key: snapshot.get(key) for key in ('current', 'playing')}
                    snapshot['items'] = [{key: item.get(key) for key in ('id', 'name', 'singer', 'requester')}
                                         for item in view['snapshot']['items']]
                theme = view.get('customTheme')
                if theme and theme.get('payload'):
                    theme = dict(theme)
                    config = theme['payload']['config']
                    theme['payload'] = {'config': {key: config[key] for key in
                        ('id', 'colors', 'layout', 'decorations', 'capture')}, 'assets': {}}
                data = json.dumps({'connected': view['connected'], 'snapshot': snapshot,
                    'message': view['message'], 'theme': view['theme'], 'customTheme': theme,
                    'window': self._preferences()}, ensure_ascii=False).encode('utf-8')
                mime = 'application/json; charset=utf-8'
            except Exception:
                handler.send_error(503)
                return True
        elif name in ASSETS:
            try:
                data = (Path(get_web_dir()) / name).read_bytes()
            except OSError:
                handler.send_error(404)
                return True
            mime = ASSETS[name]
        else:
            handler.send_error(404)
            return True
        handler.send_response(200)
        handler.send_header('Content-Type', mime)
        handler.send_header('Content-Length', str(len(data)))
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('Referrer-Policy', 'no-referrer')
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
        handler.end_headers()
        try:
            handler.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return True

    def close(self):
        with self._lock:
            self._closed = True
            server, self._server = self._server, None
        if server:
            server.shutdown()
            server.server_close()
            self._thread.join(timeout=2)
