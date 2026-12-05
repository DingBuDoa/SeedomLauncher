"""Exercise the real worker/UI against small local release fixtures."""
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import launcher
from installer import Installer
from test_installer import FixtureServer, base_zip
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest


class LauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setStyleSheet(launcher.STYLE.replace('__CHECKMARK__', (launcher.ASSETS / 'check.svg').as_posix()))

    def test_install_worker_progress_success_and_fixed_steps(self):
        with tempfile.TemporaryDirectory(prefix='seedom-ui-test-') as folder:
            root = Path(folder)
            binary = root / 'fixture-launcher.exe'
            binary.write_bytes(b'fixture')
            data = base_zip()
            with FixtureServer({'part1':data[:100], 'part2':data[100:]}) as server:
                def factory(target, patch_zip, executable, shortcut, cancel, report):
                    return Installer(target, patch_zip, binary, False, cancel, report,
                                     parts=(server.asset('part1'), server.asset('part2')),
                                     merged_hash=hashlib.sha256(data).hexdigest())
                window = launcher.Launcher()
                window.show()
                QTest.qWait(650)
                window.next.click()
                QTest.qWait(650)
                steps = window.steps.pos()
                window.path_edit.setText(str(root / 'installed'))
                window.shortcut.setChecked(False)
                window.next.click()
                QTest.qWait(120)
                self.assertEqual(window.steps.pos(), steps)
                self.assertGreater(window.stack.currentWidget().x(), 0)
                QTest.qWait(550)
                with patch.object(launcher, 'Installer', side_effect=factory), patch.object(sys, 'frozen', True, create=True):
                    window.next.click()
                    self.assertTrue(window.busy)
                    self.assertFalse(window.next.isEnabled())
                    deadline = time.monotonic() + 30
                    while window.busy and time.monotonic() < deadline:
                        self.app.processEvents()
                        time.sleep(0.01)
                    if window.busy:
                        window.worker.cancel.set()
                        window.worker.wait(25000)
                        self.app.processEvents()
                    self.assertFalse(window.busy)
                    self.assertEqual(window.progress_title.text(), '安装完成')
                    self.assertEqual(window.progress_bar.value(), 100)
                    self.assertEqual(window.installed_root, root / 'installed')
                    self.assertIn('启动拾点', window.next.text())
                    self.assertEqual(window.current_page, 4)
                    self.assertEqual(window.header_mode.text(), '拾点启动器')
                    self.assertFalse(window.footer.isVisible())
                    self.assertEqual(window.manager_page.launch_button.text(), '启动拾点    →')
                    self.assertTrue(window.manager_page.integrity_button.isVisible())
                    self.assertTrue(window.manager_page.uninstall_button.isVisible())
                    self.assertIn('欢迎使用拾点', [label.text() for label in window.manager_page.findChildren(launcher.QLabel)])
                    self.assertIsNone(window.worker.error)
                with patch.object(launcher, 'launch_application') as launch:
                    window.manager_page.launch_button.click()
                    launch.assert_called_once_with(root / 'installed')
                window.close()

    def test_existing_install_is_detected_from_receipt(self):
        with tempfile.TemporaryDirectory(prefix='seedom-manager-test-') as folder:
            root = Path(folder)
            (root / 'app').mkdir()
            (root / 'app/launch.py').touch()
            (root / 'SeedomLauncher.exe').touch()
            (root / launcher.RECEIPT).write_text(json.dumps({
                'application': 'Seedom', 'version': '1.1.1', 'target': str(root),
            }), encoding='utf-8')
            self.assertEqual(launcher.detect_installation(root / 'SeedomLauncher.exe'), root)
            (root / launcher.RECEIPT).write_text(json.dumps({
                'application': 'Other', 'version': '1.1.1', 'target': str(root),
            }), encoding='utf-8')
            self.assertIsNone(launcher.detect_installation(root / 'SeedomLauncher.exe'))


if __name__ == '__main__':
    unittest.main()
