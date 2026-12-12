"""Bounded subprocess verification of start's safe-restart contract, no GUI/login/player.
The test substitutes only the GUI lifetime, leaving real locks/control/identity/stop intact.
"""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from core.managed_lifecycle import profile, runtime, stop_record, remove_owned


def main():
    name = 'ai-restart-verification'
    children = []; logs = []
    with tempfile.TemporaryDirectory() as tmp:
        runner = Path(tmp)/'runner.py'
        runner.write_text('''import sys,threading\nfrom types import SimpleNamespace\nsys.path.insert(0, %r)\nimport core.managed_service as service\ndef fake(args,directory,context,ready):\n event=threading.Event()\n context['api']=SimpleNamespace(_workshop=SimpleNamespace(window=None),_window=SimpleNamespace(destroy=event.set))\n ready.set()\n if not event.wait(35):raise RuntimeError('test timeout')\nservice.run_gui=fake\nservice.start()\n''' % str(ROOT), encoding='utf-8')
        def launch(port):
            instance = 'verify-' + uuid.uuid4().hex
            log = (Path(tmp)/f'{instance}.log').open('w+b'); logs.append(log)
            child = subprocess.Popen([sys.executable, '-X', 'utf8', str(runner), '--service', 'preview',
                '--name', name, '--instance', instance, '--port', str(port)], cwd=ROOT, stdout=log, stderr=log)
            children.append((child, instance)); return child, instance
        def free_port():
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0)); return sock.getsockname()[1]
        def wait_ready(instance):
            end = time.monotonic()+10
            while time.monotonic()<end:
                try:
                    state = json.loads((profile('preview',name)/'active.json').read_text())
                    if state['instance'] == instance:
                        req = urllib.request.Request(f'http://127.0.0.1:{state["port"]}/_portkeeper/status')
                        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=.5) as r:
                            if json.load(r)['ready']: return state
                except (OSError, ValueError): pass
                time.sleep(.03)
            raise AssertionError('test instance did not become ready')
        try:
            first, ident = launch(free_port()); state = wait_ready(ident)
            marker = profile('preview',name)/'data'/'marker.txt'; marker.write_text('preserve-me')
            second, ident2 = launch(free_port()); state2 = wait_ready(ident2)
            assert first.wait(3) == 0 and second.poll() is None
            assert marker.read_text()=='preserve-me'
            print('PASS: direct repeated start safely stops old tree; port/run ID changes preserve profile', flush=True)
            # A foreign process with the old PID must never be stopped.
            active = profile('preview',name)/'active.json'
            corrupt = dict(state2, created=state2['created']+1); active.write_text(json.dumps(corrupt))
            refused, _ = launch(free_port()); assert refused.wait(6) != 0 and second.poll() is None
            active.write_text(json.dumps(state2))
            print('PASS: ambiguous identity refuses start and leaves old instance alive', flush=True)
            # Simultaneous calls serialize; at most one owner survives.
            third, ident3 = launch(free_port()); fourth, ident4 = launch(free_port())
            end=time.monotonic()+10
            while time.monotonic()<end:
                alive=[c for c,_ in children if c.poll() is None]
                if (len(alive)==1 and second.poll() is not None
                        and (third.poll() is not None or fourth.poll() is not None)):
                    time.sleep(.2)
                    break
                time.sleep(.05)
            assert len([c for c,_ in children if c.poll() is None])==1
            current=json.loads(active.read_text()); wait_ready(current['instance'])
            assert current['instance'] in (ident3,ident4)
            print('PASS: concurrent same-name starts leave exactly one verified foreground owner', flush=True)
            stop_record(current,'preview',name)
            for child,_ in children:child.wait(5)
            print('PASS: scoped graceful stop; all bounded test processes exited',flush=True)
        finally:
            active=profile('preview',name)/'active.json'
            if active.exists():
                state=json.loads(active.read_text())
                stop_record(state,'preview',name)
                remove_owned(active,state['token'])
                remove_owned(runtime(state['instance'])/'control.json',state['token'])
            for child,instance in children:
                child.wait(6)
                control=runtime(instance)/'control.json'
                if control.exists():control.unlink()
            for log in logs:log.close()


if __name__=='__main__':main()
