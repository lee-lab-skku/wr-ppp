"""Use the locally authenticated Claude Code CLI as a text-only writer."""
from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time


_TIMEOUT = 180
_MAX_LINE = 8 * 1024 * 1024
_CANCELLED = 'Claude 요청을 취소했습니다.'
_MODELS = {
    'sonnet': 'Claude Sonnet',
    'opus': 'Claude Opus',
    'haiku': 'Claude Haiku',
    'fable': 'Claude Fable (추가 과금 가능)',
}
_SYSTEM = 'Help write the requested report using only the supplied text. Follow the requested output format.'
_SETTINGS = json.dumps({
    'disableAllHooks': True,
    'autoMemoryEnabled': False,
    # @file expansion can happen before a tool call, even with --tools "".
    'permissions': {'deny': ['Read(//**)', 'Read(**)', 'Read(~/**)']},
})


def _executable():
    # Only native executables in absolute directories. Avoid implicit lookup
    # in the current report folder and command-shell wrappers.
    folders = [Path(p.strip('"')) for p in os.get_exec_path()]
    folders.append(Path.home() / '.local' / 'bin')
    for folder in folders:
        executable = folder / ('claude.exe' if os.name == 'nt' else 'claude')
        if executable.is_absolute() and executable.is_file() and os.access(executable, os.X_OK):
            return str(executable)
    return None


def detect() -> bool:
    return bool(_executable())


def _auth_source():
    """Report only the CLI's authentication method, never its account data."""
    fallback = 'Claude Code 설치 확인'
    try:
        with tempfile.TemporaryDirectory(prefix='wr-claude-') as folder:
            result = subprocess.run([_executable(), '--safe-mode', '--setting-sources', '',
                                     'auth', 'status', '--json'], cwd=folder, env=_environment(), timeout=5,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            return fallback
        if data.get('loggedIn') is False:
            return 'Claude Code 로그인 필요'
        if result.returncode or data.get('loggedIn') is not True:
            return fallback
        return {'claude.ai': 'claude.ai 로그인', 'api_key': 'Anthropic API 키',
                'apiKey': 'Anthropic API 키'}.get(data.get('authMethod'), 'Claude Code 인증')
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return fallback


def list_models(stop: threading.Event, *, on_auth=None) -> list[tuple[str, str]]:
    """Local --model aliases. Claude Code resolves versions and account access on each request."""
    if on_auth and not stop.is_set():
        on_auth(_auth_source())
    return [] if stop.is_set() else list(_MODELS.items())


def _environment():
    # Keep the normal CLI sign-in, but leave out report paths, IDE integration,
    # other providers' secrets and configuration inherited from the GUI.
    names = {
        'PATH', 'PATHEXT', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'PROGRAMFILES',
        'PROGRAMFILES(X86)', 'PROGRAMW6432', 'PROGRAMDATA', 'APPDATA', 'LOCALAPPDATA', 'USERPROFILE',
        'HOME', 'HOMEDRIVE', 'HOMEPATH', 'USERNAME', 'LANG', 'LC_ALL', 'HTTP_PROXY', 'HTTPS_PROXY',
        'NO_PROXY', 'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE', 'CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_OAUTH_TOKEN',
        'CLAUDE_CODE_GIT_BASH_PATH', 'ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL', 'ANTHROPIC_AUTH_TOKEN',
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    env['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC'] = '1'
    return env


def _error(detail):
    # Raw CLI diagnostics can contain account, path or request details.
    text = detail.lower()
    if any(s in text for s in ('authenticat', 'login', 'logged in', 'api key', '401', 'oauth')):
        return RuntimeError('Claude Code 인증을 확인하세요. 터미널에서 claude auth login으로 로그인할 수 있습니다.')
    if any(s in text for s in ('rate_limit', 'rate limit', 'usage limit', '429', 'quota')):
        return RuntimeError('Claude 사용 한도에 도달했습니다. 잠시 후 다시 시도하세요.')
    if 'unknown option' in text or 'unrecognized option' in text:
        return RuntimeError('Claude Code가 필요한 옵션을 지원하지 않습니다. 최신 버전으로 업데이트하세요.')
    if 'model' in text and any(s in text for s in (
            'access', 'available', 'not found', 'not_found', 'does not exist', 'invalid', 'unsupported',
            'not supported', 'not allowed', 'not enabled', 'permission', '403', '404')):
        return RuntimeError('선택한 Claude 모델을 사용할 수 없습니다. 계정 권한을 확인하거나 기본 모델로 다시 시도하세요.')
    return RuntimeError('Claude 응답을 완료하지 못했습니다. 인터넷 연결과 Claude Code 로그인을 확인하세요.')


def _stage(label, model):
    # Do not surface custom endpoints, deployment names or arbitrary CLI metadata.
    if isinstance(model, str) and re.fullmatch(r'claude-(?:sonnet|opus|haiku|fable)(?:-[0-9]{1,8}){1,3}', model):
        return f'{label} · {model}'
    return label


def _stream(lines, on_delta, on_status=None):
    chunks, final, diagnostic = [], None, ''
    for raw in lines:
        if len(raw) > _MAX_LINE:
            raise RuntimeError('Claude 응답 크기가 너무 큽니다. 요청 범위를 줄여 주세요.')
        try:
            message = json.loads(raw)
        except (ValueError, RecursionError):
            diagnostic = (diagnostic + raw[:512].decode('utf-8', 'replace'))[:2048]
            continue
        if not isinstance(message, dict):
            continue
        kind = message.get('type')
        if kind == 'system' and message.get('subtype') == 'init':
            if message.get('tools'):
                raise RuntimeError('Claude Code의 도구가 비활성화되지 않아 작성을 중단했습니다.')
            if on_status:
                on_status(_stage('응답 대기 중', message.get('model')))
        elif kind == 'stream_event':
            event = message.get('event') or {}
            if not isinstance(event, dict):
                continue
            if event.get('type') == 'message_start' and on_status:
                info = event.get('message')
                on_status(_stage('응답 생성 중', info.get('model') if isinstance(info, dict) else None))
            if event.get('type') != 'content_block_delta':
                continue
            delta = event.get('delta')
            if isinstance(delta, dict) and delta.get('type') == 'text_delta':
                text = delta.get('text')
                if isinstance(text, str) and text:
                    chunks.append(text)
                    on_delta(text)
        elif kind == 'result':
            if message.get('is_error') or message.get('subtype') != 'success':
                raise _error(str(message.get('result')) + str(message.get('errors')))
            if message.get('stop_reason') == 'max_tokens':
                raise RuntimeError('Claude 응답이 길이 제한으로 끊겼습니다. 요청 범위를 줄여 주세요.')
            final = message.get('result')
    if not isinstance(final, str) or not final.strip():
        raise _error(diagnostic)
    # The result repeats the already streamed text. Some CLI versions may
    # return just the final response, or omit a trailing delta.
    streamed = ''.join(chunks)
    if final.startswith(streamed) and len(final) > len(streamed):
        on_delta(final[len(streamed):])
    return final


def _communicate(process, prompt, on_delta, cancel, on_status):
    done = threading.Event()
    deadline = time.monotonic() + _TIMEOUT

    def write():
        try:
            with process.stdin:
                process.stdin.write(prompt.encode('utf-8'))
        except OSError:
            pass  # Early CLI exit. Its status and diagnostic are handled below.

    def watch():
        # stdin and stdout can both block, including before the first token.
        while not done.wait(.1):
            if cancel.is_set() or time.monotonic() >= deadline:
                process.kill()
                return

    writer = threading.Thread(target=write, daemon=True)
    watcher = threading.Thread(target=watch, daemon=True)
    writer.start()
    watcher.start()
    try:
        result = _stream(iter(lambda: process.stdout.readline(_MAX_LINE + 1), b''), on_delta, on_status)
        if process.wait():
            raise _error('')
    finally:
        done.set()
        if process.poll() is None:
            process.kill()
        process.wait()
        writer.join()
        watcher.join()
        if cancel.is_set():
            raise RuntimeError(_CANCELLED)
        if time.monotonic() >= deadline:
            raise RuntimeError('Claude 응답 시간이 초과되었습니다. 다시 시도하세요.')
    return result


def run(prompt: str, on_delta: Callable[[str], None], cancel: threading.Event, *,
        model: str = '', on_status: Callable[[str], None] | None = None) -> str:
    if cancel.is_set():
        raise RuntimeError(_CANCELLED)
    if not prompt.strip():
        raise RuntimeError('Claude에 전달할 내용을 입력하세요.')
    if not isinstance(model, str) or (model and model not in _MODELS):
        raise RuntimeError('Claude 모델을 목록에서 다시 선택하세요.')
    executable = _executable()
    if not executable:
        raise RuntimeError('Claude Code 실행 파일을 찾지 못했습니다. 설치 후 앱을 다시 여세요.')
    system = _SYSTEM
    # Prevent user text from invoking the CLI's @file or leading command syntax.
    if '@' in prompt or prompt.lstrip().startswith(('/', '!')):
        prompt = json.dumps(prompt, ensure_ascii=False).replace('@', r'\u0040')
        system += ' The request is encoded as a JSON string. Decode it once before responding.'
    command = [
        executable, '-p', '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
        '--safe-mode', '--setting-sources', '', '--settings', _SETTINGS, '--no-session-persistence',
        '--tools', '', '--strict-mcp-config', '--disallowedTools', 'mcp__*', '--disable-slash-commands',
        '--no-chrome', '--system-prompt', system,
    ]
    if model:
        command.extend(['--model', model])
    if on_status:
        on_status('Claude Code 실행 중')
    if cancel.is_set():
        raise RuntimeError(_CANCELLED)
    try:
        with tempfile.TemporaryDirectory(prefix='wr-claude-') as folder:
            with subprocess.Popen(command, cwd=folder, env=_environment(), shell=False,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
                return _communicate(process, prompt, on_delta, cancel, on_status)
    except OSError as exc:
        raise RuntimeError('Claude Code를 실행하지 못했습니다. 설치 상태를 확인하세요.') from exc
