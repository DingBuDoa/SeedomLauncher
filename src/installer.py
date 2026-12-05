"""Verified, cancellable fresh installation; never overwrites an existing app."""
from __future__ import annotations

from contextlib import contextmanager
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import ast
import base64
import hashlib
import http.client
import importlib.util
import json
import logging
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile


CHUNK = 1024 * 1024
PATCH_HASH = '0697d5e30a3e6cb5b13a4971da5ff3de79338cdd85f8c9ce92c2670a9f2ebe55'
MERGED_HASH = 'c958f40f701b213bb3f77399986aee292117a6401b97a8714832ad095d1b275e'
BASE_URL = 'https://github.com/DingBuDoa/Seedom/releases/download/v1.1.0/'
RECEIPT = '.seedom-launcher.json'
CACHE_DIR = '.seedom-downloads'
CACHE_MARKER = 'SeedomLauncher download cache v1'


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    sha256: str


PARTS = (
    Asset('SeedomVFX-1.1.0-windows-x64.zip.001', BASE_URL + 'SeedomVFX-1.1.0-windows-x64.zip.001', 1992294400, '9c21e79e76b26f1254639db5b377d2fd9da52841b077df49fbb582546a6be82d'),
    Asset('SeedomVFX-1.1.0-windows-x64.zip.002', BASE_URL + 'SeedomVFX-1.1.0-windows-x64.zip.002', 1619924869, 'e6bd05840fb6f7b9acaa52798386eca11e63438f3a4b2597bcbcc7bda61b3b29'),
)


class Cancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled('已取消安装，下载进度已保留。')


def digest(path, cancel=None):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(CHUNK):
            if cancel is not None:
                check_cancel(cancel)
            h.update(chunk)
    return h.hexdigest()


def write_json(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, path)


def reject_links(path):
    path = Path(path).absolute()
    for cursor in (path, *path.parents):
        if cursor.is_symlink() or cursor.is_junction():
            raise ValueError('安装路径不能包含符号链接或目录联接。')


def validate_target(target):
    target = Path(target).absolute()
    reject_links(target)
    if target == Path(target.anchor) or (target.exists() and not target.is_dir()):
        raise ValueError('请选择一个空文件夹，现有软件和文件不会被覆盖。')
    if target.exists():
        for entry in target.iterdir():
            reject_links(entry)
            marker = entry / '.owner'
            if entry.name != CACHE_DIR or not entry.is_dir() or not marker.is_file():
                raise ValueError('请选择一个空文件夹，现有软件和文件不会被覆盖。')
            for child in entry.rglob('*'):
                reject_links(child)
            if marker.read_text(encoding='utf-8') != CACHE_MARKER:
                raise ValueError('下载缓存目录无法识别，请选择其他安装位置。')
    return target


@contextmanager
def exclusive_lock(path):
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open('a+b')
    try:
        if path.stat().st_size == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError('另一个安装器正在使用这些文件，请先关闭它。') from error
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        stream.close()


def download(asset, cache, cancel, report, transfer=None):
    """Resume only an exact Content-Range; pin length and SHA-256 before use."""
    final = cache / asset.name
    partial = cache / (asset.name + '.partial')
    if final.exists():
        report(0, '校验下载文件', asset.name)
        if final.stat().st_size == asset.size and digest(final, cancel) == asset.sha256:
            if transfer:
                transfer(asset.size, 0)
            report(1, '下载 1.1.1', '已使用校验通过的缓存')
            return final
        final.unlink()
    for attempt in range(4):
        check_cancel(cancel)
        offset = partial.stat().st_size if partial.exists() else 0
        if offset == asset.size:
            report(1, '校验下载文件', asset.name)
            if digest(partial, cancel) == asset.sha256:
                if transfer:
                    transfer(asset.size, 0)
                os.replace(partial, final)
                return final
            partial.unlink()
            raise ValueError('下载文件校验失败，请重试。')
        if offset > asset.size:
            partial.unlink()
            offset = 0
        headers = {'User-Agent': 'SeedomLauncher/0.1', 'Accept-Encoding': 'identity'}
        if offset:
            headers['Range'] = f'bytes={offset}-'
        try:
            with urllib.request.urlopen(urllib.request.Request(asset.url, headers=headers), timeout=20) as response:
                status = response.status
                if status == 206:
                    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
                    if not match or int(match[1]) != offset or int(match[3]) != asset.size or int(match[2]) != asset.size - 1:
                        raise ValueError('下载服务器返回了无效的续传范围。')
                elif status == 200:
                    offset = 0
                else:
                    raise ValueError(f'下载服务器返回状态 {status}。')
                length = response.headers.get('Content-Length')
                if length is not None and int(length) != asset.size - offset:
                    raise ValueError('下载文件大小与发行清单不一致。')
                started = time.monotonic()
                initial = offset
                notified = 0.0
                if transfer:
                    transfer(offset, 0)
                with partial.open('ab' if offset else 'wb') as stream:
                    while True:
                        check_cancel(cancel)
                        # read1 returns available bytes so slow connections still update UI.
                        chunk = response.read1(64 * 1024)
                        if not chunk:
                            break
                        offset += len(chunk)
                        if offset > asset.size:
                            raise ValueError('下载文件超过预期大小。')
                        stream.write(chunk)
                        if transfer:
                            transfer(offset, len(chunk))
                        speed = (offset - initial) / max(time.monotonic() - started, 0.01)
                        if time.monotonic() - notified >= 0.1 or offset == asset.size:
                            report(offset / asset.size, '下载 1.1.1', f'{offset / 1e9:.2f} / {asset.size / 1e9:.2f} GB  ·  {speed / 1e6:.1f} MB/s')
                            notified = time.monotonic()
                if offset != asset.size:
                    raise OSError('连接中断，正在恢复下载。')
            report(1, '校验下载文件', asset.name)
            if digest(partial, cancel) != asset.sha256:
                partial.unlink()
                raise ValueError('下载文件校验失败，请重试。')
            os.replace(partial, final)
            return final
        except (OSError, urllib.error.URLError, http.client.HTTPException):
            logging.exception('Download attempt %s failed: %s', attempt + 1, asset.name)
            if attempt == 3:
                raise RuntimeError('无法完成下载，请检查网络后重试。')
            report(offset / asset.size, '正在重新连接', f'重试 {attempt + 1}/3，已下载内容会保留')
            if cancel.wait(attempt + 1):
                check_cancel(cancel)
    raise RuntimeError('下载失败')


def format_eta(seconds):
    seconds = max(1, int(seconds + 0.999))
    if seconds < 60:
        return f'{seconds} 秒'
    minutes = (seconds + 59) // 60
    if minutes < 60:
        return f'{minutes} 分钟'
    hours, minutes = divmod(minutes, 60)
    return f'{hours} 小时' + (f' {minutes} 分钟' if minutes else '')


class DownloadProgress:
    """Aggregate both transfers; cached bytes never inflate network speed."""
    def __init__(self, parts, report, clock=time.monotonic):
        self.parts = parts
        self.report = report
        self.clock = clock
        self.offsets = [0] * len(parts)
        self.states = ['正在连接'] * len(parts)
        self.total = sum(p.size for p in parts)
        self.received = 0
        self.samples = deque([(clock(), 0)])
        self.notified = float('-inf')
        self.lock = threading.Lock()

    def update(self, index, offset=None, received=0, state=None, force=False):
        with self.lock:
            now = self.clock()
            if offset is not None:
                self.offsets[index] = offset
            if state is not None:
                self.states[index] = state
            elif received:
                self.states[index] = '下载中'
            self.received += received
            self.samples.append((now, self.received))
            while len(self.samples) > 2 and self.samples[1][0] <= now - 5:
                self.samples.popleft()
            if not force and now - self.notified < 0.25:
                return
            self.notified = now
            done = sum(self.offsets)
            elapsed = now - self.samples[0][0]
            speed = (self.received - self.samples[0][1]) / max(elapsed, 0.01)
            if done == self.total:
                eta = '下载已完成，正在校验'
            elif elapsed < 1 or speed <= 0:
                eta = '预计下载剩余：估算中'
            else:
                eta = '预计下载剩余：' + format_eta((self.total - done) / speed)
            detail = f'{done / 1e9:.2f} / {self.total / 1e9:.2f} GB  ·  {speed / 1e6:.2f} MB/s\n{eta}'
            if any(s == '正在重新连接' for s in self.states):
                detail += '  ·  正在重连，下载进度已保留'
            title = '校验下载文件' if all(s in ('校验下载文件', '完成') for s in self.states) else '下载 1.1.1'
            self.report(int(60 * done / self.total), title, detail)


def download_all(parts, cache, cancel, report):
    """Two independent resumable streams, returned in archive order."""
    progress = DownloadProgress(parts, report)
    stopped = threading.Event()

    class TransferCancel:
        def is_set(self):
            return cancel.is_set() or stopped.is_set()

        def wait(self, seconds):
            end = time.monotonic() + seconds
            while not self.is_set():
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return False
                stopped.wait(min(remaining, 0.1))
            return True

    def fetch(index, asset):
        def status(fraction, title, detail):
            progress.update(index, state=title, force=True)
        def transfer(offset, received):
            progress.update(index, offset, received)
        result = download(asset, cache, TransferCancel(), status, transfer)
        progress.update(index, asset.size, state='完成', force=True)
        return result

    paths = [None] * len(parts)
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix='seedom-download') as pool:
        futures = {pool.submit(fetch, i, asset): i for i, asset in enumerate(parts)}
        try:
            for future in as_completed(futures):
                paths[futures[future]] = future.result()
        except BaseException:
            stopped.set()
            for future in futures:
                future.cancel()
            raise
    return paths


def safe_member(root, name):
    if not name or '\\' in name or ':' in name or name.startswith('/'):
        raise ValueError('压缩包包含无效路径。')
    parts = name.rstrip('/').split('/')
    reserved = {'CON', 'PRN', 'AUX', 'NUL', *[f'COM{i}' for i in range(1, 10)], *[f'LPT{i}' for i in range(1, 10)]}
    if any(not p or p in ('.', '..') or p.endswith((' ', '.')) or any(c in p for c in '<>"|?*') or any(ord(c) < 32 for c in p) or p.split('.')[0].upper() in reserved for p in parts):
        raise ValueError('压缩包包含不安全路径。')
    target = root.joinpath(*parts)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError('压缩包路径超出安装目录。')
    return target


def extract(archive, destination, cancel, report):
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        total = sum(item.file_size for item in entries)
        if shutil.disk_usage(destination).free < total + 128 * CHUNK:
            raise OSError('安装磁盘空间不足，请选择其他位置。')
        seen = set()
        for item in entries:
            check_cancel(cancel)
            safe_member(destination, item.filename)
            key = item.filename.rstrip('/').casefold()
            if key in seen or stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                raise ValueError('压缩包包含重复路径、链接或加密文件。')
            seen.add(key)
        done = 0
        for item in entries:
            check_cancel(cancel)
            target = safe_member(destination, item.filename)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(item) as source, target.open('xb') as output:
                while chunk := source.read(CHUNK):
                    check_cancel(cancel)
                    output.write(chunk)
                    done += len(chunk)
                    report(done / max(total, 1), '安装程序', item.filename)


def application_root(extracted):
    candidates = [path.parent for path in extracted.rglob('Start.bat') if (path.parent / 'app/app_info.py').is_file() and (path.parent / 'runtime/python/python.exe').is_file()]
    if len(candidates) != 1:
        raise ValueError('无法识别完整的软件安装目录。')
    return candidates[0]


def apply_patch(patch_zip, work, app, cancel, report):
    if digest(patch_zip, cancel) != PATCH_HASH:
        raise ValueError('内置补丁校验失败，请重新下载安装器。')
    folder = work / 'patch'
    folder.mkdir()
    extract(patch_zip, folder, cancel, lambda *_: None)
    manifests = list(folder.rglob('PATCH-MANIFEST.json'))
    if len(manifests) != 1:
        raise ValueError('内置补丁结构错误。')
    package = manifests[0].parent
    spec = importlib.util.spec_from_file_location('seedom_verified_patch', package / 'apply_hotfix.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    check_cancel(cancel)
    report(0, '应用更新', '正在完成 1.1.1 配置')
    module.apply(package, app)
    if module.version(app) != '1.1.1':
        raise ValueError('安装后的版本校验失败。')
    manifest = json.loads(manifests[0].read_text(encoding='utf-8'))
    for entry in manifest['files']:
        check_cancel(cancel)
        if digest(safe_member(app, entry['path']), cancel) != entry['sha256']:
            raise ValueError(f'安装后的文件校验失败：{entry["path"]}')
    report(1, '应用更新', '更新已完成')


def relocate_receipts(app, final):
    """The existing updater records absolute backup paths; fix staged paths."""
    for receipt in (app / 'patch-backups').glob('*/receipt.json'):
        data = json.loads(receipt.read_text(encoding='utf-8'))
        data['target'] = str(final)
        write_json(receipt, data)
    installed = app / 'HOTFIX-INSTALLED.json'
    data = json.loads(installed.read_text(encoding='utf-8'))
    data['backup'] = str(final / Path(data['backup']).relative_to(app))
    write_json(installed, data)
    release = app / 'RELEASE-MANIFEST.json'
    if release.exists():
        data = json.loads(release.read_text(encoding='utf-8'))
        for entry in data['files']:
            if entry['path'] == 'HOTFIX-INSTALLED.json':
                entry.update(bytes=installed.stat().st_size, sha256=digest(installed))
        data['total_bytes'] = sum(e['bytes'] for e in data['files'])
        write_json(release, data)


def create_shortcut(target, desktop=None):
    script = '''$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$desktop = if ($env:SEEDOM_SHORTCUT_DIRECTORY) { $env:SEEDOM_SHORTCUT_DIRECTORY } else { $shell.SpecialFolders.Item('Desktop') }
$linkPath = Join-Path $desktop '拾点 VFX.lnk'
if (Test-Path -LiteralPath $linkPath) { throw '桌面已存在同名快捷方式，未覆盖。' }
$link = $shell.CreateShortcut($linkPath)
$link.TargetPath = Join-Path $env:SEEDOM_INSTALL_TARGET 'SeedomLauncher.exe'
$link.WorkingDirectory = $env:SEEDOM_INSTALL_TARGET
$link.IconLocation = (Join-Path $env:SEEDOM_INSTALL_TARGET 'LOGO.ico') + ',0'
$link.Description = '拾点 VFX'
$link.Save()
'''
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    env = os.environ.copy()
    env['SEEDOM_INSTALL_TARGET'] = str(target)
    env.pop('SEEDOM_SHORTCUT_DIRECTORY', None)
    if desktop is not None:
        env['SEEDOM_SHORTCUT_DIRECTORY'] = str(desktop)
    powershell = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded], env=env, capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('软件已安装，但桌面快捷方式未创建（可能已有同名图标）。')


def launch_application(root):
    root = Path(root).resolve()
    pythonw = root / 'runtime/python/pythonw.exe'
    script = root / 'app/launch.py'
    if not pythonw.is_file() or not script.is_file():
        raise RuntimeError('安装文件不完整，请重新安装。')
    env = os.environ.copy()
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    env.pop('QT_PLUGIN_PATH', None)
    env.pop('QT_QPA_PLATFORM_PLUGIN_PATH', None)
    env['PYTHONNOUSERSITE'] = '1'
    env['TCL_LIBRARY'] = str(root / 'runtime/python/tcl/tcl8.6')
    env['TK_LIBRARY'] = str(root / 'runtime/python/tcl/tk8.6')
    # PyInstaller prepends its temporary Qt libraries to DLL lookup. Restore
    # the default before launching the application's independent runtime.
    if os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    env['PATH'] = str(root / 'runtime/cuda') + os.pathsep + env.get('PATH', '')
    for key in list(env):
        if key.startswith('_PYI_'):
            env.pop(key)
    subprocess.Popen([str(pythonw), '-B', str(script)], cwd=root, env=env, creationflags=subprocess.CREATE_NO_WINDOW)


def verify_installation(root, report=lambda *_: None):
    """Check installed files against the signed-in-installer release receipts."""
    root = Path(root).resolve()
    release_path = root / 'RELEASE-MANIFEST.json'
    hotfix_path = root / 'HOTFIX-INSTALLED.json'
    manifests = []
    for path in (release_path, hotfix_path):
        if not path.is_file():
            raise ValueError(f'缺少校验清单：{path.name}')
        try:
            manifest = json.loads(path.read_text(encoding='utf-8'))
            entries = manifest['files']
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise ValueError(f'校验清单无法读取：{path.name}') from error
        if not isinstance(entries, list):
            raise ValueError(f'校验清单格式错误：{path.name}')
        manifests.append(entries)

    expected = {}
    for entries in manifests:
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError('校验清单中包含无效条目。')
            relative = entry.get('path')
            checksum = entry.get('sha256')
            if not isinstance(relative, str) or not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{64}', checksum):
                raise ValueError('校验清单中包含无效文件信息。')
            file_path = safe_member(root, relative)
            if not file_path.resolve().is_relative_to(root):
                raise ValueError('校验清单包含越界路径。')
            previous = expected.get(relative.casefold())
            if previous is not None and previous != (relative, checksum):
                raise ValueError(f'校验清单互相冲突：{relative}')
            expected[relative.casefold()] = (relative, checksum)

    total = len(expected)
    damaged = []
    for index, (relative, checksum) in enumerate(expected.values(), 1):
        path = safe_member(root, relative)
        if not path.is_file() or digest(path) != checksum:
            damaged.append(relative)
        if index == total or index % 10 == 0:
            report(int(index * 100 / max(total, 1)), f'正在检查文件（{index}/{total}）')
    return {'checked': total, 'damaged': damaged}


def schedule_uninstall(root, process_id=None):
    """Remove only a receipt-owned installation after the running launcher exits."""
    root = Path(root).resolve()
    try:
        receipt = json.loads((root / RECEIPT).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError('找不到有效的拾点安装记录，无法卸载此目录。') from error
    if (receipt.get('application') != 'Seedom' or receipt.get('version') != '1.1.1'
            or Path(receipt.get('target', '')).resolve() != root
            or not (root / 'SeedomLauncher.exe').is_file()):
        raise ValueError('安装记录与当前目录不匹配，无法安全卸载。')

    script = r'''$ErrorActionPreference = 'Stop'
$target = $env:SEEDOM_UNINSTALL_TARGET
$pidToWait = [int]$env:SEEDOM_UNINSTALL_PID
while (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 500 }
$shell = New-Object -ComObject WScript.Shell
$linkPath = Join-Path $shell.SpecialFolders.Item('Desktop') '拾点 VFX.lnk'
if (Test-Path -LiteralPath $linkPath) {
  $link = $shell.CreateShortcut($linkPath)
  if ([IO.Path]::GetFullPath($link.TargetPath) -ieq [IO.Path]::GetFullPath((Join-Path $target 'SeedomLauncher.exe'))) {
    Remove-Item -LiteralPath $linkPath -Force
  }
}
for ($attempt = 0; $attempt -lt 60; $attempt++) {
  try { Remove-Item -LiteralPath $target -Recurse -Force; break }
  catch { Start-Sleep -Seconds 1 }
}
if (Test-Path -LiteralPath $target) { throw 'Installation directory is still in use.' }
Remove-Item -LiteralPath $PSCommandPath -Force
'''
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    env = os.environ.copy()
    env['SEEDOM_UNINSTALL_TARGET'] = str(root)
    env['SEEDOM_UNINSTALL_PID'] = str(process_id or os.getpid())
    powershell = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    command = subprocess.Popen([str(powershell), '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-EncodedCommand', encoded], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    return command.pid


def cleanup_download_cache(cache, parts):
    """Remove validated release archives while leaving unrelated files untouched."""
    cache = Path(cache)
    owner = cache.parent / '.owner'
    if not owner.is_file() or owner.read_text(encoding='utf-8') != CACHE_MARKER:
        raise ValueError('下载缓存标记不匹配，已保留缓存目录。')
    for asset in parts:
        for name in (asset.name, asset.name + '.partial'):
            path = cache / name
            if path.is_symlink() or path.is_junction():
                raise ValueError('下载缓存包含链接，已保留缓存目录。')
            if path.is_file():
                path.unlink()
    try:
        cache.rmdir()
    except OSError:
        return
    owner.unlink()
    try:
        owner.parent.rmdir()
    except OSError:
        pass


class Installer:
    def __init__(self, target, patch, launcher_exe, shortcut, cancel, report,
                 parts=PARTS, merged_hash=MERGED_HASH):
        self.target = Path(target).absolute()
        self.cache = self.target / CACHE_DIR / '1.1.1'
        self.patch = Path(patch)
        self.launcher_exe = Path(launcher_exe)
        self.shortcut = shortcut
        self.cancel = cancel
        self.report = report
        self.parts = parts
        self.merged_hash = merged_hash

    def run(self):
        target_key = hashlib.sha256(str(self.target).casefold().encode()).hexdigest()[:24]
        with exclusive_lock(Path(tempfile.gettempdir()) / ('seedom-target-' + target_key + '.lock')):
            return self._run()

    def _run(self):
        check_cancel(self.cancel)
        validate_target(self.target)
        if digest(self.patch, self.cancel) != PATCH_HASH:
            raise ValueError('内置补丁校验失败。')
        self.cache.mkdir(parents=True, exist_ok=True)
        (self.cache.parent / '.owner').write_text(CACHE_MARKER, encoding='utf-8')
        self.target.parent.mkdir(parents=True, exist_ok=True)
        work = self.target.parent / ('.seedom-install-' + uuid.uuid4().hex)
        work.mkdir()
        warnings = []
        try:
            # Each part is retained for retries. The merged archive is temporary.
            required = sum(p.size for p in self.parts)
            remaining = sum(max(0, p.size - ((self.cache / p.name).stat().st_size if (self.cache / p.name).exists() else (self.cache / (p.name + '.partial')).stat().st_size if (self.cache / (p.name + '.partial')).exists() else 0)) for p in self.parts)
            if shutil.disk_usage(self.cache).free < remaining + 128 * CHUNK:
                raise OSError('下载缓存所在磁盘空间不足。')
            if shutil.disk_usage(work).free < required + 128 * CHUNK:
                raise OSError('安装磁盘空间不足。')
            paths = download_all(self.parts, self.cache, self.cancel, self.report)
            archive = work / 'application.zip'
            self.report(61, '准备安装', '正在整理下载文件')
            with archive.open('xb') as stream:
                for path in paths:
                    with path.open('rb') as source:
                        while chunk := source.read(CHUNK):
                            check_cancel(self.cancel)
                            stream.write(chunk)
            if digest(archive, self.cancel) != self.merged_hash:
                raise ValueError('完整安装包校验失败。')
            extracted = work / 'files'
            extracted.mkdir()
            extract(archive, extracted, self.cancel, lambda fraction, title, detail: self.report(65 + int(25 * fraction), title, detail))
            archive.unlink()
            app = application_root(extracted)
            apply_patch(self.patch, work, app, self.cancel, lambda fraction, title, detail: self.report(91 + int(5 * fraction), title, detail))
            if not (app / 'runtime/python/pythonw.exe').is_file():
                raise ValueError('安装包缺少 Python 启动入口。')
            check_cancel(self.cancel)
            self.report(97, '完成配置', '正在创建启动入口')
            shutil.copy2(self.launcher_exe, app / 'SeedomLauncher.exe')
            relocate_receipts(app, self.target)
            write_json(app / RECEIPT, dict(application='Seedom', version='1.1.1', target=str(self.target), launcher='SeedomLauncher.exe'))
            validate_target(self.target)
            check_cancel(self.cancel)
            # All downloads, extraction and patching finish before the commit.
            # Carry resumable downloads into the finished installation.
            cache_root = self.target / CACHE_DIR
            staged_cache = app / CACHE_DIR
            if staged_cache.exists():
                raise ValueError('安装包包含保留的下载缓存目录。')
            cache_root.rename(staged_cache)
            try:
                self.target.rmdir()
                app.rename(self.target)
            except BaseException:
                self.target.mkdir(exist_ok=True)
                staged_cache.rename(cache_root)
                raise
            try:
                cleanup_download_cache(self.cache, self.parts)
            except Exception as error:
                logging.exception('Could not clean verified download cache')
                warnings.append(f'安装已完成，但下载缓存未能自动清理：{error}')
            if self.shortcut:
                try:
                    create_shortcut(self.target)
                except Exception as error:
                    logging.exception('Shortcut creation failed')
                    warnings.append(str(error))
            self.report(100, '安装完成', '拾点 VFX 1.1.1 已准备就绪')
            return warnings
        finally:
            # Only delete this run's generated, resolved staging directory.
            if work.parent.resolve() == self.target.parent.resolve() and work.name.startswith('.seedom-install-'):
                shutil.rmtree(work, ignore_errors=True)
