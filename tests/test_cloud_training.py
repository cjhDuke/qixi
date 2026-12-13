"""KataGo 云端训练的安全边界、安装校验和进程控制。"""
import io
import json
import sys
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import cloud_training as cloud
from web_desk import WebDesk


class CloudTrainingTests(unittest.TestCase):
    def test_metrics_follow_the_job_until_it_finishes(self):
        manager = cloud.CloudTraining(PROJECT / "nonexistent-test-directory")
        process = SimpleNamespace(stdout=io.BytesIO(b""), stdin=io.BytesIO(), wait=lambda: 0)
        remote = SimpleNamespace(contribution=lambda config: process)
        with patch.object(threading.Thread, "start"):
            manager.start("user", "secret", 1, remote=remote)
        metrics = manager.host_metrics
        self.assertIs(metrics.remote, remote)
        self.assertEqual(metrics.run_id, manager.snapshot()["runId"])
        self.assertIsNone(metrics._worker)
        with patch.object(manager, "_save_session"):
            manager._read(process, "user", "secret")
        self.assertTrue(metrics._closed.is_set())
        self.assertIsNone(manager.host_metrics)

    def test_config_quotes_credentials_and_selected_gpu(self):
        value = cloud._config(' user ', 'a#"\\b ', 4, 'opencl', 2).decode('utf-8')
        self.assertIn('username = "user"\n', value)
        self.assertIn('password = "a#\\"\\\\b "\n', value)
        self.assertIn('openclDeviceToUse = 2\n', value)
        self.assertNotIn('cudaDeviceToUse', value)
        self.assertIn('cudaDeviceToUse = 1', cloud._config('user', 'pass', 4, 'cuda', 1).decode())
        self.assertIn('rocmDeviceToUse = 1', cloud._config('user', 'pass', 4, 'rocm', 1).decode())
        self.assertIn('trtDeviceToUse = 0', cloud._config('user', 'pass', 4, 'tensorrt', 0).decode())
        self.assertNotIn('DeviceToUse', cloud._config('user', 'pass', 4).decode())

    def test_config_rejects_control_characters_invalid_ranges_and_types(self):
        for args in [('u\nserverUrl=x', 'p', 4), ('u', 'p\rkey=x', 4), ('u', '', 4),
                     ('u', 'p', True), ('u', 'p', 0), ('u', 'p', 65),
                     ('u', 'p', 4, 'other', 1), ('u', 'p', 4, 'opencl', -1),
                     ('u', 'p', 4, 'opencl', True)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                cloud._config(*args)

    def test_untrusted_archive_paths_are_rejected_before_writing(self):
        for bad in ('../escape.dll', 'C:/escape.dll', '..\\escape.dll'):
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('katago.exe', b'engine')
                z.writestr(bad, b'bad')
            payload = archive.getvalue()
            # zipfile normalizes backslashes on Windows when writing the fixture.
            if '\\' in bad:
                payload = payload.replace(b'../escape.dll', b'..\\escape.dll')
            destination = PROJECT / 'app' / 'models' / 'should-not-be-created'
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cloud._extract_release(payload, destination, cloud.FALLBACK_RELEASE)
            self.assertFalse(destination.exists())

    def test_download_requires_matching_sha256(self):
        payload = b'not the official file'
        with patch.object(cloud, '_request', return_value=io.BytesIO(payload)):
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                cloud._download_release(cloud.FALLBACK_RELEASE)

    def test_release_lookup_uses_official_opencl_asset_and_fallback(self):
        with patch.object(cloud, '_request', side_effect=OSError('offline')):
            self.assertEqual(cloud.latest_opencl_release(), cloud.FALLBACK_RELEASE)
        release = {'tag_name': 'v1.99.0', 'assets': [{
            'name': 'katago-v1.99.0-opencl-windows-x64.zip', 'digest': 'sha256:' + 'a' * 64,
            'browser_download_url': 'https://github.com/lightvector/KataGo/releases/download/v1.99.0/katago-v1.99.0-opencl-windows-x64.zip'}]}
        with patch.object(cloud, '_request', return_value=io.BytesIO(json.dumps([release]).encode())):
            self.assertEqual(cloud.latest_opencl_release()['tag'], 'v1.99.0')
        release['assets'][0]['browser_download_url'] = 'https://example.org/fake.zip'
        with patch.object(cloud, '_request', return_value=io.BytesIO(json.dumps([release]).encode())):
            self.assertEqual(cloud.latest_opencl_release(), cloud.FALLBACK_RELEASE)

    def test_log_redacts_credentials_and_counts_actual_upload_line(self):
        manager = cloud.CloudTraining(PROJECT / 'nonexistent-test-directory')
        output = b'Connected to https://katagotraining.org/\npassword s3cret user user123\nFinished game 1 (training), uploaded sgf test\n'
        process = SimpleNamespace(stdout=io.BytesIO(output), stdin=io.BytesIO(), wait=lambda: 0)
        manager.process, manager.phase = process, 'starting'
        manager._read(process, 'user123', 's3cret')
        snapshot = manager.snapshot()
        self.assertEqual(snapshot['phase'], 'stopped')
        self.assertEqual(snapshot['uploaded'], 1)
        self.assertNotIn('s3cret', str(snapshot))
        self.assertNotIn('user123', str(snapshot))

    def test_graceful_stop_sends_quit_and_keeps_current_games(self):
        manager = cloud.CloudTraining(PROJECT / 'nonexistent-test-directory')
        stdin = io.BytesIO()
        manager.process = SimpleNamespace(stdin=stdin, poll=lambda: None)
        manager.phase = 'running'
        manager.stop()
        self.assertEqual(stdin.getvalue(), b'quit\n')
        self.assertEqual(manager.snapshot()['phase'], 'stopping')

    def test_upload_is_counted_even_when_password_matches_log_text(self):
        manager = cloud.CloudTraining(PROJECT / 'nonexistent-test-directory')
        process = SimpleNamespace(stdout=io.BytesIO(b'Finished game 1 (training), uploaded sgf test\n'),
                                  stdin=io.BytesIO(), wait=lambda: 0)
        manager.process, manager.phase = process, 'running'
        manager._read(process, 'user123', 'game')
        self.assertEqual(manager.snapshot()['uploaded'], 1)

    def test_http_auth_failure_is_kept_as_a_readable_error(self):
        manager = cloud.CloudTraining(PROJECT / 'nonexistent-test-directory')
        output = b'''Error when requesting initial run parameters from server: Server returned error 401: Invalid username/password.
---RESPONSE---------------------
Status Code: 401
Header: Content-Type: application/json
Header: Nel: {"report_to":"cf-nel","success_fraction":0.0}
Header: Server: cloudflare
Body:
{"detail":"Invalid username/password."}

'''
        process = SimpleNamespace(stdout=io.BytesIO(output), stdin=io.BytesIO(), wait=lambda: 1)
        manager.process, manager.phase = process, 'starting'
        manager._read(process, 'user', 'secret')
        snapshot = manager.snapshot()
        self.assertEqual(snapshot['phase'], 'error')
        self.assertIn('用户名或密码错误', snapshot['message'])
        self.assertIn('HTTP 401', '\n'.join(snapshot['logs']))
        self.assertNotIn('Header:', '\n'.join(snapshot['logs']))
        self.assertNotIn('Invalid username/password', '\n'.join(snapshot['logs']))
        self.assertNotIn('secret', str(snapshot))

    def test_version_rejected_stops_retries_and_preserves_hash(self):
        manager = cloud.CloudTraining(PROJECT / 'nonexistent-test-directory')
        response = (b'Status Code: 400\nBody:\nThis version of KataGo is not enabled for distributed. '
                    b'please enable the following version hash: d91ea855110dae53\n')
        process = SimpleNamespace(stdout=io.BytesIO(response * 3), stdin=io.BytesIO(),
                                  wait=lambda **kwargs: 0)
        manager.process, manager.phase = process, 'running'
        manager._read(process, 'user', 'secret')
        snapshot = manager.snapshot()
        self.assertEqual(snapshot['phase'], 'error')
        self.assertIn('d91ea855110dae53', snapshot['message'])
        self.assertIn('未启用', snapshot['message'])
        self.assertEqual(len(snapshot['logs']), 1)

    def test_http_server_failure_keeps_the_server_detail(self):
        manager = cloud.CloudTraining(PROJECT / 'nonexistent-test-directory')
        output = b'''---RESPONSE---------------------
Status Code: 503
Header: Server: cloudflare
Body:
{"detail":"temporarily unavailable"}

'''
        process = SimpleNamespace(stdout=io.BytesIO(output), stdin=io.BytesIO(), wait=lambda: 1)
        manager.process, manager.phase = process, 'starting'
        manager._read(process, 'user', 'secret')
        snapshot = manager.snapshot()
        self.assertIn('HTTP 503', snapshot['message'])
        self.assertIn('服务器说明：temporarily unavailable', snapshot['logs'])

    def test_cloudflare_html_body_is_summarized_instead_of_logged_raw(self):
        manager = cloud.CloudTraining(PROJECT / 'nonexistent-test-directory')
        output = b'''Status Code: 403
Header: Server: cloudflare
Body:
<html><title>Just a moment...</title><body>challenge</body></html>

'''
        process = SimpleNamespace(stdout=io.BytesIO(output), stdin=io.BytesIO(), wait=lambda: 1)
        manager.process, manager.phase = process, 'starting'
        manager._read(process, 'user', 'secret')
        snapshot = manager.snapshot()
        self.assertIn('HTTP 403', snapshot['message'])
        self.assertIn('网页拦截响应', '\n'.join(snapshot['logs']))
        self.assertNotIn('<html>', str(snapshot['logs']))

    def test_web_action_validates_shape_and_passes_gpu_choice(self):
        web = object.__new__(WebDesk)
        web.main_thread = threading.get_ident()
        calls = []
        web.cloud_training = SimpleNamespace(start=lambda *args, **kwargs: calls.append((args, kwargs)))
        web.remote_compute = {"contribution": None}
        web._sync = lambda: None
        web.dispatch('startCloudTraining', {'username': 'u', 'password': 'p', 'games': 4,
                                            'backend': 'cuda', 'device': 1})
        self.assertEqual(calls, [(('u', 'p', 4, 'cuda', 1), {"remote": None})])
        endpoint = object()
        web.remote_compute["contribution"] = endpoint
        web.dispatch('startCloudTraining', {'username': 'u', 'password': 'p', 'games': 4})
        self.assertIs(calls[-1][1]["remote"], endpoint)
        with self.assertRaises(ValueError):
            web.dispatch('startCloudTraining', {'username': 'u', 'password': 'p', 'games': 4, 'unexpected': 1})

    def test_custom_engine_runs_in_worktree_data_directory_without_password_in_command(self):
        manager = cloud.CloudTraining(PROJECT)
        manager.engine = Path(sys.executable)
        pipe = SimpleNamespace(name=r'\\.\pipe\test', close=lambda: None)
        process = SimpleNamespace()
        with patch.object(cloud, '_ConfigPipe', return_value=pipe), \
             patch.object(cloud.subprocess, 'Popen', return_value=process) as popen, \
             patch.object(cloud.threading, 'Thread'):
            manager.start('user', 'secret', 4)
        self.assertEqual(popen.call_args.kwargs['cwd'], str(PROJECT))
        self.assertNotIn('secret', str(popen.call_args.args[0]))
        self.assertEqual(cloud.data_root(), PROJECT / 'app' / 'models' / 'katago-contribute')


if __name__ == '__main__':
    unittest.main()
