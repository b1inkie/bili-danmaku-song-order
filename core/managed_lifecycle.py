"""Windows-only, project-owned identity/locking/graceful restart for managed GUI."""
import ctypes
from ctypes import wintypes as w
from contextlib import contextmanager
import json
import msvcrt
import os
from pathlib import Path
import re
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PROJECT = 'bili-danmaku-song-order'


def identifier(value):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
        raise ValueError('Invalid instance/name ID')
    return value


def normal(path):
    return os.path.normcase(os.path.realpath(path).removeprefix('\\\\?\\'))


def profile(service, name):
    if service not in ('gui', 'preview'):
        raise ValueError('Unknown service')
    return ROOT / 'artifacts' / 'portkeeper' / 'profiles' / service / identifier(name)


def runtime(instance):
    return ROOT / 'artifacts' / 'portkeeper' / identifier(instance)


def atomic_json(path, value):
    temporary = path.with_name(path.name + '.' + str(os.getpid()) + '.tmp')
    try:
        temporary.write_text(json.dumps(value), encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def file_lock(path, timeout=12):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as file:
        deadline = time.monotonic() + timeout
        while True:
            file.seek(0)
            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Logical instance locked; refusing parallel start: ' + str(path))
                time.sleep(.05)
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def kernel():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]; k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]; k.WaitForSingleObject.restype = w.DWORD
    k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    return k


def process_identity(pid):
    k = kernel()
    h = k.OpenProcess(0x101000, False, pid)  # query limited information + synchronize
    if not h:
        if ctypes.get_last_error() == 87: return None  # verified nonexistent PID
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if k.WaitForSingleObject(h, 0) == 0: return None
        created, exited, system, user = (w.FILETIME() for _ in range(4))
        if not k.GetProcessTimes(h, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(system), ctypes.byref(user)):
            raise ctypes.WinError(ctypes.get_last_error())
        size = w.DWORD(32768); path = ctypes.create_unicode_buffer(size.value)
        if not k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return {'pid': pid, 'created': (created.dwHighDateTime << 32) | created.dwLowDateTime,
                'executable': normal(path.value)}
    finally:
        k.CloseHandle(h)


def process_handles(pid):
    """Snapshot descendants, retain handles (not reusable PID numbers). Fail closed on access errors."""
    class Entry(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
                    ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                    ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD), ('exe', w.WCHAR*260)]
    k = kernel()
    k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]; k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    snapshot = k.CreateToolhelp32Snapshot(2, 0)
    if snapshot == ctypes.c_void_p(-1).value: raise ctypes.WinError(ctypes.get_last_error())
    parents = {}; entry = Entry(); entry.size = ctypes.sizeof(entry)
    try:
        found = k.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            parents[entry.pid] = entry.parent
            found = k.Process32NextW(snapshot, ctypes.byref(entry))
    finally: k.CloseHandle(snapshot)
    descendants = {pid}
    while True:
        added = {child for child, parent in parents.items() if parent in descendants}
        if added <= descendants: break
        descendants.update(added)
    handles = []
    try:
        for child in descendants:
            handle = k.OpenProcess(0x100000, False, child)
            if handle: handles.append(handle)
            elif ctypes.get_last_error() != 87: raise ctypes.WinError(ctypes.get_last_error())
        return k, handles
    except BaseException:
        for handle in handles: k.CloseHandle(handle)
        raise


IDENTITY_FIELDS = ('project', 'root', 'service', 'name', 'instance', 'pid', 'created', 'executable', 'token', 'port')


def validate_record(state, service, name, instance=None, port=None):
    if (state.get('project') != PROJECT or state.get('root') != normal(ROOT)
            or state.get('service') != service or state.get('name') != name
            or (instance is not None and state.get('instance') != instance)
            or (port is not None and state.get('port') != port)
            or not isinstance(state.get('pid'), int) or state['pid'] <= 0
            or not isinstance(state.get('port'), int) or not 1024 <= state['port'] <= 65535
            or not isinstance(state.get('created'), int) or not isinstance(state.get('token'), str)
            or len(state['token']) < 32):
        raise RuntimeError('Ownership/identity mismatch; not stopping or starting')
    identifier(state['instance'])
    current = process_identity(state['pid'])
    if current is not None and any(current[key] != state.get(key) for key in ('pid', 'created', 'executable')):
        raise RuntimeError('PID reused or executable changed; refusing to stop')
    return current


def request(state, path, post=False):
    req = urllib.request.Request(f'http://127.0.0.1:{state["port"]}/_portkeeper/{path}',
        data=b'' if post else None, headers={'Authorization': 'Bearer ' + state['token']})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=1) as response:
        return json.load(response)


def stop_record(state, service, name, instance=None, port=None):
    """Already-dead records are allowed only if the recorded process tree is also gone."""
    alive = validate_record(state, service, name, instance, port)
    k, handles = process_handles(state['pid'])
    try:
        if alive is None:
            if any(k.WaitForSingleObject(h, 0) != 0 for h in handles):
                raise RuntimeError('Parent exited but descendants remain; not starting')
            return
        identity = request(state, 'identity')
        if any(identity.get(key) != state[key] for key in IDENTITY_FIELDS):
            raise RuntimeError('Control endpoint identity mismatch; not stopping')
        result = request(state, 'stop', post=True)
        if not result.get('ok'): raise RuntimeError('GUI rejected graceful stop')
        deadline = time.monotonic() + 3.3
        while time.monotonic() < deadline:
            if all(k.WaitForSingleObject(h, 0) == 0 for h in handles):
                print('Verified process tree exit: ' + state['instance'], flush=True)
                return
            time.sleep(.05)
        raise RuntimeError('GUI process tree stop timed out; not forced; new start refused')
    finally:
        for handle in handles: k.CloseHandle(handle)


def remove_owned(path, token):
    """Old teardown may never remove another run's record."""
    try:
        if json.loads(path.read_text('utf-8')).get('token') == token:
            path.unlink()
    except FileNotFoundError:
        pass


def stop_previous(directory, service, name):
    active = directory / 'active.json'
    if active.exists():
        state = json.loads(active.read_text('utf-8'))
        stop_record(state, service, name)
        remove_owned(active, state['token'])
        remove_owned(runtime(state['instance']) / 'control.json', state['token'])
    # Unknown live owner without an active record must not be overwritten.
    with file_lock(directory / 'running.lock', timeout=0):
        pass
