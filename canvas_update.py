"""R2 发布包校验。只接收程序文件，不接收用户数据。"""
import hashlib
import http.client
import io
import json
from pathlib import PurePosixPath
import re
import stat
import zipfile


PUBLIC_ROOT = 'https://infinitecanvas.lao-hu.com'
LATEST_URL = PUBLIC_ROOT + '/canvas-releases/latest.json'
MAX_PACKAGE_BYTES = 100 * 1024 * 1024
MAX_EXPANDED_BYTES = 500 * 1024 * 1024
PYTHON_VERSION_FILE = '.python-version'
WINDOWS_PYTHON_RELEASES = {
    '3.14.5': {
        'url': 'https://www.python.org/ftp/python/3.14.5/python-3.14.5-amd64.zip',
        'bytes': 35_999_773,
        'sha256': 'c66c6e75aba5cc0434541089127557010da2af9f6ef653abc14bdb694fdf3594',
    },
}


def parse_python_version(value):
    if not isinstance(value, str):
        raise ValueError('Python 版本文件格式无效')
    version = value.strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('Python 版本文件必须包含完整版本号，例如 3.14.5')
    return version


def required_python_version(root):
    path = Path(root) / PYTHON_VERSION_FILE
    try:
        return parse_python_version(path.read_text(encoding='utf-8-sig'))
    except OSError as exc:
        raise ValueError(f'缺少 Python 版本文件 {path.name}，请重新运行软件更新器') from exc


def interpreter_version(python):
    """读取真实解释器版本；文件名和路径不能作为版本证据。"""
    try:
        result = subprocess.run(
            [str(python), '-c', 'import platform; print(platform.python_version())'],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return None
    output = (result.stdout or '').strip().splitlines()
    return output[-1].strip() if output else None


def _python_matches(python, target_version):
    return Path(python).is_file() and interpreter_version(python) == target_version


def venv_python(env_root, platform=None):
    platform = platform or os.name
    return Path(env_root) / ('Scripts/python.exe' if platform == 'nt' else 'bin/python')


def package_url(manifest):
    version = manifest.get('version', '')
    if not isinstance(version, str) or not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9._-]{0,79}', version):
        raise ValueError('更新版本号无效')
    return PUBLIC_ROOT + '/canvas-releases/' + version + '/update.zip'


def allowed_file(path):
    if not isinstance(path, str) or '\\' in path or ':' in path:
        return False
    parts = path.split('/')
    if any(p in {'', '.', '..'} for p in parts):
        return False
    if any(token in path.lower() for token in ('backup', 'broken-before', 'stable-before', '__pycache__')):
        return False
    if path.startswith('canvas_core/'):
        return PurePosixPath(path).suffix == '.py'
    if path.startswith(('static/', 'data/model_capabilities/')):
        return True
    return len(parts) == 1 and (PurePosixPath(path).suffix in {'.py', '.sh', '.bat', '.command'} or path in {'VERSION', '.python-version', 'requirements.txt'}) and path != 'get-pip.py'


def validate_package(body, manifest):
    """全部校验成功才返回文件；调用方不得边解包边覆盖正在运行的程序。"""
    if manifest.get('schema_version') != 1:
        raise ValueError('不支持的更新包格式')
    version = manifest.get('version', '')
    if not isinstance(version, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,80}', version):
        raise ValueError('更新版本号无效')
    if len(body) > MAX_PACKAGE_BYTES or len(body) != manifest.get('bytes') or hashlib.sha256(body).hexdigest() != manifest.get('sha256'):
        raise ValueError('更新包大小或 SHA-256 校验失败')
    records = manifest.get('files')
    if not isinstance(records, list) or not records or len(records) > 20000:
        raise ValueError('更新文件清单无效')
    expected = {}
    folded = set()
    for record in records:
        name = record.get('path')
        if not allowed_file(name) or name.casefold() in folded:
            raise ValueError(f'不允许或重复的更新路径：{name}')
        folded.add(name.casefold())
        expected[name] = record
    required = {PYTHON_VERSION_FILE, 'VERSION', 'main.py', 'requirements.txt', 'model_capabilities.py',
                'project_storage.py', 'studio_modules.py', 'static/release_update.py', 'static/update-notes.json'}
    if not required.issubset(expected):
        raise ValueError('更新包缺少必要程序文件')
    result = {}
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        infos = archive.infolist()
        if len(infos) != len(expected) or sum(i.file_size for i in infos) > MAX_EXPANDED_BYTES:
            raise ValueError('更新包文件数量或解压大小异常')
        for info in infos:
            name = info.filename
            if name not in expected or name in result or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError('更新包含额外文件、重复文件或符号链接')
            data = archive.read(info)
            record = expected[name]
            if len(data) != record.get('bytes') or hashlib.sha256(data).hexdigest() != record.get('sha256'):
                raise ValueError(f'文件校验失败：{name}')
            if name.endswith('.py'):
                compile(data, name, 'exec')
            result[name] = data
    if result['VERSION'].decode('utf-8').strip() != version or json.loads(result['static/update-notes.json']).get('version') != version:
        raise ValueError('更新包版本与清单不一致')
    parse_python_version(result[PYTHON_VERSION_FILE].decode('utf-8-sig'))
    return result


# 单文件升级入口可放入旧安装目录直接运行，不依赖旧版本更新器。
import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
import urllib.request
import threading
from pathlib import Path


def write_state(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    os.replace(temp, path)


# Only the launcher consumes this cache, once, before spawning the server.
# Browser input never supplies a URL, file path, manifest or install command.
_auto_lock = threading.Lock()
_downloading = False


def _preference(root):
    return Path(root) / 'data/settings/automatic-updates.json'


def _auto_dir(root):
    return Path(root) / 'cache/automatic-updates'


def _read_update_state(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def auto_enabled(root):
    path = _preference(root)
    return not (Path(root) / '.git').exists() and (
        not path.exists() or _read_update_state(path).get('enabled') is True)


def auto_status(root):
    with _auto_lock:
        directory = _auto_dir(root)
        state = _read_update_state(directory / 'status.json')
        if state.get('status') == 'ready' and not all((directory / name).is_file()
                                                       for name in ('pending.json','update.zip')):
            state = {}
        return {'enabled': auto_enabled(root), 'downloading': _downloading,
                'status': state.get('status', 'idle'), 'version': state.get('version', '')}


def set_auto_enabled(root, enabled):
    with _auto_lock:
        write_state(_preference(root), {'enabled': enabled})
        if not enabled:
            for name in ('pending.json', 'update.zip', 'status.json'):
                (_auto_dir(root) / name).unlink(missing_ok=True)


def _eligible(root, manifest):
    version = manifest['version']
    package_url(manifest)
    if manifest.get('schema_version') != 1 or not re.fullmatch(r'\d+(?:\.\d+)+', version):
        return False
    current = (Path(root) / 'VERSION').read_text(encoding='utf-8').strip()
    parts = lambda v: tuple(map(int, re.findall(r'\d+', v)))
    failed = _read_update_state(Path(root) / 'cache/runtime/last-update.json')
    return (parts(version) > parts(current) and
            not (failed.get('status') == 'rolled_back' and failed.get('version') == version))


def download_automatic(root, manifest):
    """Fetch and verify an official archive without importing or running the new version."""
    global _downloading
    directory = _auto_dir(root)
    status = directory / 'status.json'
    with _auto_lock:
        if _downloading or not auto_enabled(root) or not _eligible(root, manifest):
            return
        previous = _read_update_state(status)
        if previous.get('version') == manifest['version']:
            if previous.get('status') == 'install_failed':
                return
            if previous.get('status') == 'ready' and (directory/'pending.json').is_file() and (directory/'update.zip').is_file():
                return
        _downloading = True
    try:
        body = fetch_bytes(package_url(manifest), MAX_PACKAGE_BYTES)
        validate_package(body, manifest)
        with _auto_lock:
            if not auto_enabled(root):
                return
            directory.mkdir(parents=True, exist_ok=True)
            temporary = directory / 'download.tmp'
            temporary.write_bytes(body)
            os.replace(temporary, directory / 'update.zip')
            write_state(directory / 'pending.json', manifest)
            write_state(status, {'status': 'ready', 'version': manifest['version']})
    except Exception:
        with _auto_lock:
            if auto_enabled(root):
                write_state(status, {'status':'download_failed', 'version':manifest['version']})
        raise
    finally:
        with _auto_lock:
            _downloading = False


def install_pending(root):
    """Cold start only. A bad download or failed preparation must not block normal startup."""
    root = Path(root)
    directory = _auto_dir(root)
    pending = directory / 'pending.json'
    if not pending.is_file() or not auto_enabled(root):
        return False
    tasks = root / 'data/indexes/canvas_tasks.json'
    if tasks.exists():
        items = _read_update_state(tasks).get('items')
        if not isinstance(items, list) or any(not isinstance(t, dict) or t.get('status') in
                                              ('running', 'queued') for t in items):
            return False
    manifest = _read_update_state(pending)
    archive = directory / 'update.zip'
    version = manifest.get('version', '')
    status = directory / 'status.json'
    # Reconfirm the release on the official domain. Local cache metadata alone
    # must not authorize an installation, including a subsequently withdrawn build.
    try:
        public = json.loads(fetch_bytes(LATEST_URL, 4 * 1024 * 1024, timeout=3))
        if not isinstance(public, dict) or not public.get('sha256'):
            return False
    except (OSError, ValueError, http.client.HTTPException):
        print('暂时无法核对正式版本，保留下载，下次启动再检查。', flush=True)
        return False
    try:
        if public != manifest or not _eligible(root, public):
            status.unlink(missing_ok=True)
            return False
        print(f'正在校验并安装已下载的版本 {version}，请勿关闭启动窗口。', flush=True)
        if archive.stat().st_size > MAX_PACKAGE_BYTES:
            raise ValueError('自动更新包过大')
        job = stage_release(root, manifest, archive.read_bytes())
        prepare_job(root, job)
        if not auto_enabled(root) or not _eligible(root, manifest):
            return False
        status.unlink(missing_ok=True)
        apply_job(root, job)
        return True
    except Exception as exc:
        if (root / 'cache/runtime/update-transaction.json').exists():
            recover(root)
        print(f'自动更新未完成，继续使用原版本：{exc}', flush=True)
        try:
            write_state(status, {'status': 'install_failed', 'version': version})
        except OSError:
            pass
        return False
    finally:
        for path in (pending, archive):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _runtime_candidates(root, platform=None):
    root = Path(root).resolve()
    platform = platform or os.name
    candidates = []
    pointer = root / 'cache/runtime/active-environment.json'
    if pointer.exists():
        try:
            env = Path(json.loads(pointer.read_text(encoding='utf-8'))['python']).absolute()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError('升级运行环境记录损坏，请运行 canvas_update.py --recover') from exc
        if not env.parent.resolve().is_relative_to((root / 'cache/update-environments').resolve()):
            raise ValueError('升级运行环境无效，请运行 canvas_update.py --recover 或恢复安装')
        candidates.append(env)
    candidates.append(venv_python(root / '.venv', platform))
    return candidates


def find_runtime_python(root, target_version, platform=None):
    """只返回已安装到受管环境且与目标版本完全一致的解释器。"""
    return next((str(path) for path in _runtime_candidates(root, platform)
                 if _python_matches(path, target_version)), None)


def runtime_python(root, target_version=None, platform=None):
    root = Path(root).resolve()
    target_version = parse_python_version(target_version) if target_version else required_python_version(root)
    python = find_runtime_python(root, target_version, platform)
    if python:
        return python
    raise RuntimeError(
        f'当前未安装 Python {target_version} 的画布运行环境。请运行“安装依赖”完成安全迁移；'
        '原有 Python 环境和作品数据会保留。'
    )


def _bootstrap_candidates(root, platform=None):
    root = Path(root).resolve()
    platform = platform or os.name
    candidates = []
    if platform == 'nt':
        candidates.append(root / 'python/python.exe')
    candidates.append(venv_python(root / '.venv', platform))
    candidates.append(Path(sys.executable))
    names = ('python3.14', 'python3', 'python') if platform != 'nt' else ('python3.14.exe', 'python.exe')
    for name in names:
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    return list(dict.fromkeys(candidates))


def ensure_windows_python(root, target_version):
    """下载并验证官方完整 Windows Python，仅作为创建标准 venv 的引导解释器。"""
    root = Path(root).resolve()
    target_version = parse_python_version(target_version)
    release = WINDOWS_PYTHON_RELEASES.get(target_version)
    if release is None:
        raise RuntimeError(f'尚无经过校验的 Windows Python {target_version} 安装包，未更改现有环境。')
    base = root / 'cache/runtime/python-bootstrap'
    base.mkdir(parents=True, exist_ok=True)
    folder = base / f"{target_version}-{release['sha256'][:12]}"
    candidate = folder / 'python.exe'
    if _python_matches(candidate, target_version):
        return str(candidate)

    archive_path = base / f"python-{target_version}-amd64-{release['sha256'][:12]}.zip"
    data = archive_path.read_bytes() if archive_path.is_file() else b''
    if len(data) != release['bytes'] or hashlib.sha256(data).hexdigest() != release['sha256']:
        archive_path.unlink(missing_ok=True)
        data = fetch_bytes(release['url'], release['bytes'])
        if len(data) != release['bytes'] or hashlib.sha256(data).hexdigest() != release['sha256']:
            raise ValueError('官方 Python 安装包大小或 SHA-256 校验失败，未安装或切换环境。')
        temporary_archive = archive_path.with_suffix('.download')
        temporary_archive.write_bytes(data)
        os.replace(temporary_archive, archive_path)
    if len(data) != release['bytes'] or hashlib.sha256(data).hexdigest() != release['sha256']:
        raise ValueError('缓存的官方 Python 安装包校验失败，未安装或切换环境。')

    temporary_root = base / ('.extract-' + uuid.uuid4().hex)
    temporary_root.mkdir()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > 20000 or sum(item.file_size for item in infos) > 400 * 1024 * 1024:
                raise ValueError('官方 Python 安装包展开大小异常')
            for item in infos:
                name = item.filename.replace('\\', '/')
                parts = PurePosixPath(name).parts
                if (not name or name.startswith('/') or ':' in name or '..' in parts
                        or stat.S_ISLNK(item.external_attr >> 16)):
                    raise ValueError('官方 Python 安装包包含不安全路径')
            archive.extractall(temporary_root)
        extracted_python = temporary_root / 'python.exe'
        if not extracted_python.is_file() or interpreter_version(extracted_python) != target_version:
            raise ValueError('官方 Python 安装包缺少目标解释器或版本不符')
        if folder.exists():
            # 保留可能仍被其他任务使用的目录，不覆盖；使用校验值隔离的新路径。
            folder = base / f"{target_version}-{release['sha256'][:12]}-{uuid.uuid4().hex[:8]}"
            candidate = folder / 'python.exe'
        os.replace(temporary_root, folder)
        return str(candidate)
    finally:
        if temporary_root.exists():
            shutil.rmtree(temporary_root, ignore_errors=True)


def bootstrap_python(root, target_version):
    root = Path(root).resolve()
    target_version = parse_python_version(target_version)
    for candidate in _bootstrap_candidates(root):
        if _python_matches(candidate, target_version):
            return str(candidate)
    if os.name == 'nt':
        return ensure_windows_python(root, target_version)
    raise RuntimeError(
        f'需要 Python {target_version} 才能运行此版本。请从 https://www.python.org/downloads/ '
        '安装该版本后重新运行安装依赖；现有环境不会被覆盖。'
    )


def environment(root):
    env = dict(os.environ)
    for key, folder in [('TMPDIR','tmp'),('TMP','tmp'),('TEMP','tmp'),('PIP_CACHE_DIR','pip')]:
        dest = Path(root) / 'cache/runtime' / folder
        dest.mkdir(parents=True, exist_ok=True)
        env[key] = str(dest)
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', INFINITE_CANVAS_AUTO_RELOAD='0')
    return env


def requirements_key(path):
    return '\n'.join(line.strip() for line in Path(path).read_text(encoding='utf-8-sig').splitlines() if line.strip() and not line.lstrip().startswith('#'))


def run_checked(command, root, log, timeout=900):
    with Path(log).open('ab') as output:
        result = subprocess.run(command, cwd=root, env=environment(root), stdout=output, stderr=output, timeout=timeout)
    if result.returncode:
        raise RuntimeError('升级检查失败，当前版本未切换。详细日志：' + str(log))


def fetch_bytes(url, limit, *, timeout=60):
    request = urllib.request.Request(url, headers={'User-Agent': 'LaohuInfiniteCanvas-Updater/1.0'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('升级下载超过大小限制')
    return data


def github_release():
    """固定同一个提交和 Git blob 校验，避免下载过程中主分支变化。"""
    from concurrent.futures import ThreadPoolExecutor
    commit = json.loads(fetch_bytes('https://api.github.com/repos/LaohuAD/laohu-creative-studio/commits/main', 4 * 1024 * 1024))['sha']
    tree = json.loads(fetch_bytes(f'https://api.github.com/repos/LaohuAD/laohu-creative-studio/git/trees/{commit}?recursive=1', 8 * 1024 * 1024))
    if tree.get('truncated'):
        raise ValueError('GitHub 文件目录不完整')
    entries = [e for e in tree['tree'] if e['type']=='blob' and allowed_file(e['path'])]
    if sum(e.get('size',0) for e in entries) > MAX_EXPANDED_BYTES:
        raise ValueError('GitHub 程序超过大小限制')
    def read(entry):
        import urllib.parse
        data = fetch_bytes(f'https://raw.githubusercontent.com/LaohuAD/laohu-creative-studio/{commit}/' + urllib.parse.quote(entry['path']), MAX_PACKAGE_BYTES)
        if hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest() != entry['sha']:
            raise ValueError('GitHub 文件校验失败：' + entry['path'])
        return entry['path'], data
    with ThreadPoolExecutor(max_workers=4) as pool:
        files = dict(pool.map(read, entries))
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    body = archive.getvalue()
    manifest = {'schema_version':1,'version':files['VERSION'].decode().strip(),'commit':commit,
                'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body),
                'files':[{'path':n,'bytes':len(d),'sha256':hashlib.sha256(d).hexdigest()} for n,d in files.items()],
                'update_notes':json.loads(files['static/update-notes.json'])}
    return manifest, body


def stage_release(root, manifest=None, body=None):
    root = Path(root).resolve()
    if manifest is None:
        manifest = json.loads(fetch_bytes(LATEST_URL, 4 * 1024 * 1024))
    if body is None:
        body = fetch_bytes(package_url(manifest), MAX_PACKAGE_BYTES)
    files = validate_package(body, manifest)
    current = root / 'VERSION'
    if current.exists():
        parts = lambda v: tuple(int(x) for x in re.findall(r'\d+', v))
        if parts(manifest['version']) <= parts(current.read_text(encoding='utf-8').strip()):
            raise ValueError('目标版本不高于当前版本，未进行覆盖或降级')
    job = root / 'cache/update-jobs' / uuid.uuid4().hex
    stage = job / 'program'
    stage.mkdir(parents=True)
    for name, content in files.items():
        target = stage.joinpath(*name.split('/'))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    write_state(job / 'release.json', manifest)
    return job


def probe_program(stage, python, log):
    # 在独立程序目录启动实际 HTTP 服务；不读取用户作品、密钥或素材。
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    expected = (Path(stage) / 'VERSION').read_text(encoding='utf-8').strip()
    with Path(log).open('ab') as output:
        process = subprocess.Popen([python, '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(port)], cwd=stage, env=environment(stage), stdout=output, stderr=output)
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline = time.monotonic() + 60
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    with opener.open(f'http://127.0.0.1:{port}/api/app-info', timeout=1) as response:
                        info = json.load(response)
                    if info.get('version') == expected and info.get('repo_url') == 'https://github.com/LaohuAD/laohu-creative-studio':
                        return
                except (OSError, ValueError):
                    pass
                time.sleep(.2)
            raise RuntimeError('新版启动验证失败，当前版本未切换。日志：' + str(log))
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def prepare_job(root, job):
    root, job = Path(root).resolve(), Path(job).resolve()
    if not job.is_relative_to(root / 'cache/update-jobs'):
        raise ValueError('升级任务目录无效')
    stage = job / 'program'
    manifest = json.loads((job / 'release.json').read_text(encoding='utf-8'))
    log = job / 'prepare.log'
    target_version = required_python_version(stage)
    python = find_runtime_python(root, target_version)
    changed = (python is None or not (root / 'requirements.txt').exists()
               or requirements_key(root / 'requirements.txt') != requirements_key(stage / 'requirements.txt'))
    if changed:
        # 版本或依赖有变化时新建 side-by-side venv，不改当前运行环境。
        bootstrap = bootstrap_python(root, target_version)
        env_root = root / 'cache/update-environments' / job.name
        if env_root.exists():
            raise RuntimeError('此更新任务已有未完成的运行环境，未覆盖；请恢复或重新下载更新。')
        run_checked([bootstrap, '-m', 'venv', str(env_root)], root, log)
        python = str(venv_python(env_root))
        if interpreter_version(python) != target_version:
            raise RuntimeError(f'新建运行环境版本不是 Python {target_version}，旧环境保持不变。')
        run_checked([python, '-m', 'pip', 'install', '-r', str(stage / 'requirements.txt')], root, log)
    run_checked([python, '-m', 'pip', 'check'], root, log, 60)
    for record in manifest['files']:
        path = stage.joinpath(*record['path'].split('/'))
        if path.suffix == '.py':
            compile(path.read_bytes(), str(path), 'exec')
    probe_program(stage, python, log)
    write_state(job / 'prepared.json', {'python':python, 'python_version':target_version, 'new_environment':changed})
    return manifest


def safe_target(root, name):
    if not allowed_file(name):
        raise ValueError('升级路径不允许：' + str(name))
    target = Path(root).joinpath(*name.split('/'))
    if not target.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('升级路径越界：' + name)
    return target


def program_inventory(root):
    root = Path(root)
    paths = list(root.glob('*'))
    for folder in ('static', 'canvas_core', 'data/model_capabilities'):
        paths.extend((root / folder).rglob('*'))
    return {p.relative_to(root).as_posix() for p in paths if p.is_file() and allowed_file(p.relative_to(root).as_posix())}


def recover(root):
    root = Path(root).resolve()
    journal = root / 'cache/runtime/update-transaction.json'
    if not journal.exists():
        return False
    state = json.loads(journal.read_text(encoding='utf-8'))
    backup = root / 'backups/application-updates' / state['id']
    if not backup.resolve().is_relative_to(root / 'backups/application-updates'):
        raise ValueError('升级恢复目录无效')
    for name in state['files']:
        target = safe_target(root, name)
        target.with_name(target.name + '.upgrade-tmp').unlink(missing_ok=True)
        saved = backup / 'program' / name
        if saved.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(saved, target)
        else:
            target.unlink(missing_ok=True)
    pointer = root / 'cache/runtime/active-environment.json'
    saved_pointer = backup / 'environment.json'
    if saved_pointer.exists():
        shutil.copy2(saved_pointer, pointer)
    else:
        pointer.unlink(missing_ok=True)
    # 仅恢复本轮备份的结构化数据，不触碰用户媒体文件。
    saved_data = backup / 'data'
    if saved_data.exists():
        for path in (root / 'data').rglob('*'):
            relative = path.relative_to(root / 'data')
            if path.is_file() and relative.parts[0] not in {'model_capabilities','update_backups','update_staging'} and relative.as_posix() not in state.get('data_files', []):
                path.unlink()
        for path in saved_data.rglob('*'):
            if path.is_file():
                target = root / 'data' / path.relative_to(saved_data)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
    write_state(root / 'cache/runtime/last-update.json', {'status':'rolled_back','version':state['version'],'backup':str(backup)})
    journal.unlink()
    return True


def apply_job(root, job):
    # 调用方必须先停止自己管理的服务，不能在线替换正在加载的模块。
    root, job = Path(root).resolve(), Path(job).resolve()
    if not job.is_relative_to(root / 'cache/update-jobs'):
        raise ValueError('升级任务目录无效')
    if (root / 'cache/runtime/update-transaction.json').exists():
        raise RuntimeError('已有未完成升级，请先恢复')
    manifest = json.loads((job / 'release.json').read_text(encoding='utf-8'))
    prepared = json.loads((job / 'prepared.json').read_text(encoding='utf-8'))
    stage = job / 'program'
    target_version = required_python_version(stage)
    prepared_python = Path(prepared.get('python', '')).absolute()
    if prepared.get('python_version') != target_version or interpreter_version(prepared_python) != target_version:
        raise ValueError('准备好的运行环境与更新包声明版本不一致，取消切换。')
    if prepared.get('new_environment'):
        if not prepared_python.parent.resolve().is_relative_to((root / 'cache/update-environments').resolve()):
            raise ValueError('新运行环境路径不在项目缓存中，取消切换。')
    for record in manifest['files']:
        path = safe_target(stage, record['path'])
        if hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
            raise ValueError('暂存文件已改变，取消升级')
    current = program_inventory(root)
    incoming = {r['path'] for r in manifest['files']}
    affected = sorted(current | incoming)
    backup = root / 'backups/application-updates' / job.name
    backup.mkdir(parents=True, exist_ok=False)
    for name in current:
        source = safe_target(root, name)
        dest = backup / 'program' / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
    data = root / 'data'
    if data.exists():
        shutil.copytree(data, backup / 'data', ignore=shutil.ignore_patterns('update_backups','update_staging','model_capabilities'))
    pointer = root / 'cache/runtime/active-environment.json'
    if pointer.exists():
        shutil.copy2(pointer, backup / 'environment.json')
    state = {'id':job.name,'files':affected,'version':manifest['version'],
             'data_files':[p.relative_to(backup / 'data').as_posix() for p in (backup / 'data').rglob('*') if p.is_file()]}
    write_state(root / 'cache/runtime/update-transaction.json', state)
    try:
        for name in affected:
            target = safe_target(root, name)
            if name in incoming:
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + '.upgrade-tmp')
                shutil.copy2(stage / name, temporary)
                os.replace(temporary, target)
                if os.name != 'nt' and target.suffix in {'.sh','.command'}:
                    target.chmod(target.stat().st_mode | 0o111)
            elif name.startswith(('static/', 'canvas_core/')):
                target.unlink(missing_ok=True)
        if prepared['new_environment']:
            write_state(pointer, {'python':prepared['python']})
    except BaseException:
        recover(root)
        raise
    return state


def finish(root):
    root = Path(root)
    journal = root / 'cache/runtime/update-transaction.json'
    if journal.exists():
        state = json.loads(journal.read_text(encoding='utf-8'))
        write_state(root / 'cache/runtime/last-update.json', {'status':'succeeded','version':state['version']})
        journal.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='老胡无限画布安全升级。旧安装请先关闭画布服务，再运行此文件。')
    parser.add_argument('--root', default=str(Path(__file__).resolve().parent))
    parser.add_argument('--recover', action='store_true')
    parser.add_argument('--source', choices=['r2','github'], default='r2')
    args = parser.parse_args()
    root = Path(args.root).resolve()
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1',3000)) == 0:
            raise SystemExit('请先关闭画布服务再升级；升级器不会结束其他进程。')
    try:
        if args.recover:
            print('已恢复上次未完成升级' if recover(root) else '没有未完成升级')
        else:
            if (root / 'cache/runtime/update-transaction.json').exists():
                recover(root)
            print('正在下载、准备依赖并验证新版，请稍候…', flush=True)
            job = stage_release(root, *github_release()) if args.source == 'github' else stage_release(root)
            prepare_job(root, job)
            apply_job(root, job)
            try:
                probe_program(root, runtime_python(root), job / 'installed-check.log')
            except BaseException:
                recover(root)
                raise
            finish(root)
            print('升级完成。请使用原启动脚本打开画布。')
    except Exception as exc:
        raise SystemExit(str(exc))
