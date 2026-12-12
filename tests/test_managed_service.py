"""Portkeeper contract without opening GUI/login/player."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class ManagedServiceTests(unittest.TestCase):
    def test_data_override_does_not_move_resources(self):
        from core.app_dir import get_app_dir, get_web_dir, get_web_url
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            'BILI_SONGDESK_DATA_DIR': folder, 'BILI_SONGDESK_WEB_URL': 'http://127.0.0.1:18763'}):
            self.assertEqual(Path(get_app_dir()), Path(folder))
            self.assertEqual(Path(get_web_dir()), ROOT / 'web')
            self.assertEqual(get_web_url('workshop.html'), 'http://127.0.0.1:18763/workshop.html')

    def test_registration_targets_files_and_explicit_interpreter(self):
        config = json.loads((ROOT/'dev-services.json').read_text('utf-8'))
        self.assertEqual(config['id'], 'bili-danmaku-song-order')
        for service in config['services']:
            self.assertTrue(Path(service['program']).is_file())
            self.assertIn('.dev-services/start.py', service['args'])
            self.assertEqual(service['ports'][0]['onConflict'], 'allocate')
            self.assertIn('.dev-services/stop.py', service['stop']['args'])
            self.assertLessEqual(service['stop']['timeoutMs'], 5000)

    def test_logical_profile_does_not_depend_on_run_id_or_port(self):
        from core.managed_lifecycle import profile
        self.assertEqual(profile('gui', 'main'), profile('gui', 'main'))
        self.assertNotEqual(profile('gui', 'main'), profile('preview', 'main'))
        for service in json.loads((ROOT/'dev-services.json').read_text('utf-8'))['services']:
            self.assertIn('--name', service['args'])
            self.assertIn('--service', service['args'])
            self.assertEqual(service['args'][service['args'].index('--name')+1],
                             service['stop']['args'][service['stop']['args'].index('--name')+1])

    def test_stop_failure_does_not_replace_record(self):
        from core.managed_lifecycle import stop_previous
        state = {'token': 'original'}
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder); active = directory/'active.json'
            active.write_text(json.dumps(state))
            with patch('core.managed_lifecycle.stop_record', side_effect=RuntimeError('refused')):
                with self.assertRaisesRegex(RuntimeError, 'refused'):
                    stop_previous(directory, 'preview', 'ai-test')
            self.assertEqual(json.loads(active.read_text()), state)

    def test_old_cleanup_cannot_delete_new_identity(self):
        from core.managed_lifecycle import remove_owned
        with tempfile.TemporaryDirectory() as folder:
            active = Path(folder)/'active.json'; active.write_text(json.dumps({'token': 'new'}))
            remove_owned(active, 'old')
            self.assertTrue(active.exists())
            remove_owned(active, 'new')
            self.assertFalse(active.exists())

    def test_pid_reuse_and_foreign_identity_refuse_stop(self):
        from core.managed_lifecycle import validate_record, PROJECT, normal, process_identity
        state = dict(project=PROJECT, root=normal(ROOT), service='preview', name='ai-test',
                     instance='test-run', port=23456, token='a'*40, **process_identity(os.getpid()))
        with patch('core.managed_lifecycle.process_identity', return_value={
                'pid': state['pid'], 'created': state['created']+1, 'executable':state['executable']}):
            with self.assertRaisesRegex(RuntimeError, 'PID reused'):
                validate_record(state, 'preview', 'ai-test')
        with self.assertRaisesRegex(RuntimeError, 'Ownership'):
            validate_record(state, 'gui', 'ai-test')

    def test_instance_id_rejects_path_traversal(self):
        from core.managed_service import instance_directory
        for value in ('../other', 'x/y', '', 'x'*101):
            with self.assertRaises(ValueError): instance_directory(value)

    def test_exact_port_conflict_fails_no_fallback(self):
        import uuid
        instance = 'unit-conflict-' + uuid.uuid4().hex
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0)); listener.listen()
            result = subprocess.run([sys.executable, str(ROOT/'.dev-services/start.py'), '--preview',
                '--port', str(listener.getsockname()[1]), '--instance', instance, '--name', instance], cwd=ROOT,
                capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'self.socket.bind', result.stderr)
        self.assertTrue(b'10013' in result.stderr or b'10048' in result.stderr, result.stderr)
        self.assertNotIn(b'Bound GUI resource/control', result.stdout)
        self.assertFalse((ROOT/'artifacts/portkeeper'/instance/'control.json').exists())


if __name__ == '__main__':
    unittest.main()
