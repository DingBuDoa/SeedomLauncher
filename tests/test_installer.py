"""Small local HTTP fixtures; never downloads the multi-GB release."""
import hashlib
import base64
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from installer import (Asset, Installer, Cancelled, download, extract, digest,
                       RECEIPT, exclusive_lock, safe_member, create_shortcut, launch_application,
                       DownloadProgress, download_all, verify_installation, schedule_uninstall)


class FixtureServer:
    def __init__(self, data, barrier=None):
        self.data = data
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                name = self.path.lstrip('/')
                body = owner.data[name]
                header = self.headers.get('Range')
                owner.requests.append((name, header))
                if barrier is not None:
                    barrier.wait(timeout=5)
                offset = int(header.split('=')[1].split('-')[0]) if header else 0
                if name == 'ignored':
                    offset = 0
                self.send_response(206 if header and name != 'ignored' else 200)
                if header and name != 'ignored':
                    actual = offset + 1 if name == 'bad-range' else offset
                    self.send_header('Content-Range', f'bytes {actual}-{len(body)-1}/{len(body)}')
                self.send_header('Content-Length', str(len(body)-offset))
                self.end_headers()
                self.wfile.write(body[offset:])

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def asset(self, name, expected=None):
        data = self.data[name]
        return Asset(name, f'http://127.0.0.1:{self.server.server_port}/{name}', len(data), expected or hashlib.sha256(data).hexdigest())


def base_zip():
    stream = io.BytesIO()
    files = {
        'Start.bat': b'@echo off',
        'app/app_info.py': b"APP_VERSION = '1.1.0'\n",
        'app/launch.py': b'# launch fixture',
        'runtime/python/python.exe': b'fixture-runtime',
        'runtime/python/pythonw.exe': b'fixture-runtime-windowed',
        'runtime/fastmap/fastmap/container.py': b'# fixture-container',
        'config/settings.json': b'{"fixture":true}',
    }
    entries = [dict(path=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()) for name, data in files.items()]
    files['RELEASE-MANIFEST.json'] = json.dumps(dict(application='Seedom', version='1.1.0', files=entries)).encode()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr('SeedomVFX-1.1.0/' + name, data)
    return stream.getvalue()


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='seedom-installer-test-')
        self.root = Path(self.temporary.name)
        self.cache = self.root / 'cache'
        self.cache.mkdir()
        self.cancel = threading.Event()
        self.report = lambda *args: None

    def tearDown(self):
        self.temporary.cleanup()

    def test_resume_and_verified_cache(self):
        data = b'download fixture' * 10000
        with FixtureServer({'part': data}) as server:
            (self.cache / 'part.partial').write_bytes(data[:321])
            result = download(server.asset('part'), self.cache, self.cancel, self.report)
            self.assertEqual(result.read_bytes(), data)
            self.assertEqual(server.requests[0], ('part', 'bytes=321-'))
            download(server.asset('part'), self.cache, self.cancel, self.report)
            self.assertEqual(len(server.requests), 1)

    def test_parallel_downloads_preserve_order_and_resume(self):
        data = {'part1': b'a' * 180000, 'part2': b'b' * 120000}
        with FixtureServer(data, barrier=threading.Barrier(2)) as server:
            (self.cache / 'part1.partial').write_bytes(data['part1'][:123])
            parts = (server.asset('part1'), server.asset('part2'))
            paths = download_all(parts, self.cache, self.cancel, self.report)
            self.assertEqual([p.read_bytes() for p in paths], list(data.values()))
            self.assertIn(('part1', 'bytes=123-'), server.requests)

    def test_eta_uses_total_remaining_and_excludes_cached_bytes_from_speed(self):
        now = [0.0]
        events = []
        parts = (Asset('a', '', 10000000, ''), Asset('b', '', 10000000, ''))
        progress = DownloadProgress(parts, lambda *event: events.append(event), clock=lambda: now[0])
        progress.update(0, 10000000, state='完成', force=True)
        self.assertIn('估算中', events[-1][2])
        now[0] = 2.0
        progress.update(1, 2000000, 2000000, force=True)
        self.assertEqual(events[-1][0], 36)
        self.assertIn('1.00 MB/s', events[-1][2])
        self.assertIn('预计下载剩余：8 秒', events[-1][2])
        now[0] = 9.0
        progress.update(1, force=True)
        self.assertIn('估算中', events[-1][2])
        progress.update(1, 10000000, state='完成', force=True)
        self.assertIn('下载已完成', events[-1][2])

    def test_ignored_range_restarts(self):
        with FixtureServer({'ignored': b'valid contents' * 100}) as server:
            (self.cache / 'ignored.partial').write_bytes(b'wrong bytes')
            result = download(server.asset('ignored'), self.cache, self.cancel, self.report)
            self.assertEqual(result.read_bytes(), server.data['ignored'])

    def test_bad_range_and_corruption_rejected(self):
        with FixtureServer({'bad-range': b'data' * 100, 'corrupt': b'data'}) as server:
            (self.cache / 'bad-range.partial').write_bytes(b'data')
            with self.assertRaisesRegex(ValueError, '续传范围'):
                download(server.asset('bad-range'), self.cache, self.cancel, self.report)
            with self.assertRaisesRegex(ValueError, '校验失败'):
                download(server.asset('corrupt', '0' * 64), self.cache, self.cancel, self.report)
            self.assertFalse((self.cache / 'corrupt').exists())

    def test_cancellation_keeps_partial(self):
        data = b'x' * (3 * 1024 * 1024)
        with FixtureServer({'part': data}) as server:
            def cancel_after_chunk(*args):
                self.cancel.set()
            with self.assertRaises(Cancelled):
                download(server.asset('part'), self.cache, self.cancel, cancel_after_chunk)
            partial = self.cache / 'part.partial'
            self.assertTrue(partial.exists())
            self.assertGreater(partial.stat().st_size, 0)
            self.cancel.clear()
            self.assertEqual(download(server.asset('part'), self.cache, self.cancel, self.report).read_bytes(), data)

    def test_unsafe_archives_rejected(self):
        for name in ('../escape', '/absolute', 'C:/escape', 'app/CON.txt', 'app/file:stream', 'app\\escape'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_member(self.root, name)
        for names in (('App/a.py', 'app/A.py'), ('../escape',)):
            archive = self.root / 'unsafe.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                for name in names:
                    bundle.writestr(name, 'bad')
            destination = self.root / ('out-' + str(len(names)))
            destination.mkdir()
            with self.assertRaises(ValueError):
                extract(archive, destination, self.cancel, self.report)
            self.assertFalse(any(destination.iterdir()))

    def make_installer(self, server, target=None, **kwargs):
        launcher = self.root / 'launcher-fixture.exe'
        launcher.write_bytes(b'test-launcher')
        return Installer(target or self.root / 'installed', ROOT / 'assets/patch-1.1.1.zip',
                         launcher, False, self.cancel, self.report,
                         parts=(server.asset('part1'), server.asset('part2')),
                         merged_hash=kwargs.get('merged_hash', hashlib.sha256(server.data['part1'] + server.data['part2']).hexdigest()))

    def test_real_bundled_patch_end_to_end_and_relocated_backup(self):
        data = base_zip()
        mid = len(data) // 2
        with FixtureServer({'part1': data[:mid], 'part2': data[mid:]}) as server:
            target = self.root / 'installed'
            target.mkdir()
            warnings = self.make_installer(server, target).run()
            self.assertEqual(warnings, [])
            installed = json.loads((target / RECEIPT).read_text(encoding='utf-8'))
            self.assertEqual(installed['version'], '1.1.1')
            self.assertEqual((target / 'config/settings.json').read_bytes(), b'{"fixture":true}')
            self.assertEqual((target / 'SeedomLauncher.exe').read_bytes(), b'test-launcher')
            hotfix = json.loads((target / 'HOTFIX-INSTALLED.json').read_text(encoding='utf-8'))
            backup = Path(hotfix['backup'])
            receipt = json.loads((backup / 'receipt.json').read_text(encoding='utf-8'))
            self.assertEqual(receipt['target'], str(target))
            for entry in hotfix['files']:
                self.assertEqual(digest(target / entry['path']), entry['sha256'])
            release = json.loads((target / 'RELEASE-MANIFEST.json').read_text(encoding='utf-8'))
            for entry in release['files']:
                self.assertEqual(digest(target / entry['path']), entry['sha256'])
            result = verify_installation(target)
            self.assertEqual(result['damaged'], [])
            self.assertGreater(result['checked'], 0)
            self.assertFalse((target / '.seedom-downloads').exists())
            spec = importlib.util.spec_from_file_location('restore_test', backup / 'apply_hotfix.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.restore(target, backup)
            self.assertEqual(module.version(target), '1.1.0')
            self.assertFalse(list(self.root.glob('.seedom-install-*')))

    def test_integrity_check_reports_missing_changed_and_rejects_traversal(self):
        root = self.root / 'integrity'
        root.mkdir()
        good = b'original'
        (root / 'good.bin').write_bytes(good)
        (root / 'changed.bin').write_bytes(b'changed')
        entries = [
            {'path':'good.bin', 'sha256':hashlib.sha256(good).hexdigest()},
            {'path':'changed.bin', 'sha256':hashlib.sha256(b'expected').hexdigest()},
            {'path':'missing.bin', 'sha256':hashlib.sha256(b'missing').hexdigest()},
        ]
        manifest = json.dumps({'files': entries})
        (root / 'RELEASE-MANIFEST.json').write_text(manifest, encoding='utf-8')
        (root / 'HOTFIX-INSTALLED.json').write_text(json.dumps({'files': []}), encoding='utf-8')
        result = verify_installation(root)
        self.assertEqual(result['checked'], 3)
        self.assertEqual(result['damaged'], ['changed.bin', 'missing.bin'])
        entries[0]['path'] = '../escape'
        (root / 'RELEASE-MANIFEST.json').write_text(json.dumps({'files': entries}), encoding='utf-8')
        with self.assertRaises(ValueError):
            verify_installation(root)

    def test_uninstall_requires_matching_receipt_and_schedules_background_cleanup(self):
        root = self.root / 'uninstall'
        root.mkdir()
        (root / 'SeedomLauncher.exe').touch()
        (root / RECEIPT).write_text(json.dumps({
            'application':'Seedom', 'version':'1.1.1', 'target':str(root),
        }), encoding='utf-8')
        with patch('installer.subprocess.Popen') as process:
            schedule_uninstall(root, process_id=1234)
        args, kwargs = process.call_args
        self.assertIn('-EncodedCommand', args[0])
        self.assertEqual(kwargs['env']['SEEDOM_UNINSTALL_TARGET'], str(root.resolve()))
        self.assertEqual(kwargs['env']['SEEDOM_UNINSTALL_PID'], '1234')
        self.assertIn('Remove-Item -LiteralPath $target -Recurse -Force', base64.b64decode(args[0][-1]).decode('utf-16le'))
        (root / RECEIPT).write_text(json.dumps({
            'application':'Other', 'version':'1.1.1', 'target':str(root),
        }), encoding='utf-8')
        with self.assertRaises(ValueError):
            schedule_uninstall(root)

    def test_existing_directory_never_overwritten(self):
        target = self.root / 'installed'
        target.mkdir()
        sentinel = target / 'keep.txt'
        sentinel.write_text('existing project')
        with FixtureServer({'part1': b'a', 'part2': b'b'}) as server:
            with self.assertRaisesRegex(ValueError, '空文件夹'):
                self.make_installer(server, target).run()
            self.assertFalse(server.requests)
        self.assertEqual(sentinel.read_text(), 'existing project')

    def test_failed_install_leaves_empty_destination_and_no_staging(self):
        data = base_zip()
        with FixtureServer({'part1': data[:100], 'part2': data[100:]}) as server:
            target = self.root / 'installed'
            target.mkdir()
            with self.assertRaisesRegex(ValueError, '安装包校验失败'):
                self.make_installer(server, target, merged_hash='0' * 64).run()
            self.assertTrue(target.is_dir())
            self.assertEqual([p.name for p in target.iterdir()], ['.seedom-downloads'])
            self.assertFalse(list(self.root.glob('.seedom-install-*')))
            self.assertTrue((target / '.seedom-downloads/1.1.1/part1').exists())
            self.make_installer(server, target).run()
            self.assertTrue((target / RECEIPT).is_file())
            self.assertFalse((target / '.seedom-downloads').exists())

    def test_failed_patch_never_commits(self):
        data = base_zip()
        with FixtureServer({'part1': data[:100], 'part2': data[100:]}) as server:
            with patch('installer.apply_patch', side_effect=RuntimeError('fixture patch failure')):
                with self.assertRaisesRegex(RuntimeError, 'patch failure'):
                    self.make_installer(server).run()
            self.assertFalse((self.root / 'installed' / RECEIPT).exists())
            self.assertTrue((self.root / 'installed/.seedom-downloads/1.1.1/part1').exists())
            self.assertFalse(list(self.root.glob('.seedom-install-*')))

    def test_shortcut_warning_does_not_undo_success(self):
        data = base_zip()
        with FixtureServer({'part1': data[:100], 'part2': data[100:]}) as server:
            installer = self.make_installer(server)
            installer.shortcut = True
            with patch('installer.create_shortcut', side_effect=RuntimeError('fixture shortcut failure')):
                warnings = installer.run()
            self.assertEqual(warnings, ['fixture shortcut failure'])
            self.assertTrue((self.root / 'installed' / RECEIPT).is_file())
            self.assertFalse((self.root / 'installed' / '.seedom-downloads').exists())

    def test_only_one_download_owner(self):
        path = self.root / 'lock'
        with exclusive_lock(path):
            with self.assertRaisesRegex(RuntimeError, '另一个安装器'):
                with exclusive_lock(path):
                    pass

    def test_actual_shortcut_creation_in_temporary_folder(self):
        desktop = self.root / 'desktop'
        desktop.mkdir()
        target = self.root / "安装目录 ' & $test"
        target.mkdir()
        create_shortcut(target, desktop)
        shortcut = desktop / '拾点 VFX.lnk'
        self.assertTrue(shortcut.is_file())
        original = shortcut.read_bytes()
        with self.assertRaisesRegex(RuntimeError, '快捷方式未创建'):
            create_shortcut(target, desktop)
        self.assertEqual(shortcut.read_bytes(), original)

    def test_launch_uses_application_runtime_and_cleans_environment(self):
        target = self.root / 'launch-target'
        (target / 'runtime/python').mkdir(parents=True)
        (target / 'app').mkdir()
        (target / 'runtime/python/pythonw.exe').touch()
        (target / 'app/launch.py').touch()
        with patch.dict('os.environ', {'PYTHONHOME':'unrelated', 'PYTHONPATH':'unrelated', 'QT_PLUGIN_PATH':'unrelated'}), patch('installer.subprocess.Popen') as process:
            launch_application(target)
            args, kwargs = process.call_args
            self.assertEqual(args[0][0], str(target / 'runtime/python/pythonw.exe'))
            self.assertNotIn('PYTHONHOME', kwargs['env'])
            self.assertNotIn('QT_PLUGIN_PATH', kwargs['env'])
            self.assertEqual(kwargs['cwd'], target)


if __name__ == '__main__':
    unittest.main()
