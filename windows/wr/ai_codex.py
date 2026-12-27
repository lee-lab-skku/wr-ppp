"""Codex app-server model discovery and ephemeral, text-only writing requests."""
from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time


_DISABLED = (
    'shell_tool', 'unified_exec', 'shell_snapshot', 'view_image', 'image_generation',
    'apps', 'plugins', 'remote_plugin', 'hooks', 'browser_use', 'computer_use',
    'code_mode', 'code_mode_host', 'js_repl', 'multi_agent', 'multi_agent_v2',
    'memories', 'skill_search', 'skill_mcp_dependency_install', 'remote_control',
    'tool_suggest', 'auth_elicitation',
)
_OPTIONS = (
    'sandbox_mode="read-only"', 'approval_policy="never"', 'model_provider="openai"',
    'web_search="disabled"', 'agents.enabled=false', 'project_doc_max_bytes=0',
    'developer_instructions=""', 'features.skip_host_skill_discovery=true',
    'skills.include_instructions=false', 'include_environment_context=false',
    'include_environment_context_time=false', 'include_apps_instructions=false',
    'memories.generate_memories=false', 'memories.use_memories=false',
    'history.persistence="none"', 'analytics.enabled=false', 'feedback.enabled=false', 'notify=[]',
    'otel.log_user_prompt=false', 'otel.exporter="none"', 'otel.trace_exporter="none"',
    *(f'features.{name}=false' for name in _DISABLED),
)
_INSTRUCTIONS = ('You are a text-only writing assistant. Use only the supplied message. '
                 'Return the requested answer directly, without tools or progress commentary.')
_LOGIN = 'Codex 로그인을 확인하세요. 터미널에서 codex login 후 다시 시도하세요.'
_ISOLATION = 'Codex의 작업 환경을 분리할 수 없습니다. CLI 버전과 전역 지침 설정을 확인하세요.'
_FAILURE = 'Codex 요청을 완료하지 못했습니다. CLI 버전과 로그인, 네트워크 상태를 확인하세요.'
_CANCELLED = 'Codex 요청을 취소했습니다.'
_TIMEOUT = 180
_CATALOG_TIMEOUT = 12
_CATALOG_PAGES = 32
_MAX_LINE = 8 * 1024 * 1024


def _binary() -> Path | None:
    """Resolve npm's native binary, avoiding cmd.exe and intermediate Node processes."""
    for entry in os.environ.get('PATH', '').split(os.pathsep):
        folder = Path(entry.strip('"'))
        if not folder.is_absolute():
            continue
        executable = folder / ('codex.exe' if os.name == 'nt' else 'codex')
        if executable.is_file() and os.access(executable, os.X_OK):
            return executable
        if (folder / 'codex.cmd').is_file():
            package = folder / 'node_modules/@openai/codex'
            for base in (package, *package.glob('node_modules/@openai/codex-win32-*')):
                for binary in base.glob('vendor/*/*/codex.exe'):
                    if binary.is_file():
                        return binary
    return None


def detect() -> bool:
    return _binary() is not None


def _catalog(rpc):
    """Use the signed-in account's picker. A CLI default can belong to another account."""
    models = {}
    cursor = None
    seen = set()
    for number in range(_CATALOG_PAGES):
        page = rpc(10 + number, 'model/list', {'includeHidden': False, 'limit': 100, 'cursor': cursor})
        for entry in page['data']:
            if (entry.get('model') and not entry.get('hidden')
                    and 'text' in entry.get('inputModalities', ['text'])):
                models.setdefault(entry['model'], entry)
        cursor = page.get('nextCursor')
        if not cursor:
            break
        if cursor in seen:
            raise RuntimeError(_FAILURE)
        seen.add(cursor)
    else:
        raise RuntimeError(_FAILURE)
    if not models:
        raise RuntimeError('현재 Codex 계정에서 사용할 수 있는 글쓰기 모델을 찾지 못했습니다.')
    return sorted(models.values(), key=lambda m: (
        not m.get('isDefault'), m.get('defaultReasoningEffort') not in ('low', 'minimal', 'none')))


def _options(rpc):
    options = []
    for index, item in enumerate(_catalog(rpc)):
        label = item.get('displayName') or item['model']
        if index == 0 and not label.endswith(' · 기본'):
            label += ' · 기본'
        options.append((item['model'], label))
    return options


def _select_model(rpc, override):
    # A saved model can stop being available after a login or workspace change.
    models = _catalog(rpc)
    requested = (override or '').strip() or models[0]['model']
    chosen = next((m for m in models if m['model'] == requested), None)
    if chosen is None:
        raise RuntimeError('선택한 Codex 모델을 사용할 수 없습니다. 목록을 새로 고친 뒤 다시 선택하세요.')
    efforts = {e['reasoningEffort'] for e in chosen.get('supportedReasoningEfforts', [])}
    return chosen['model'], {'effort': 'low'} if 'low' in efforts else {}


def _error_message(error):
    if isinstance(error, dict):
        info = error.get('codexErrorInfo')
        if info == 'unauthorized' or error.get('code') == 401:
            return _LOGIN
        if info == 'usageLimitExceeded':
            return 'Codex 사용량 한도에 도달했습니다. 계정의 남은 사용량을 확인하세요.'
    return _FAILURE


def _request(process, prompt, emit, model, status, cancel):
    """Use the v2 JSONL protocol. Never relay CLI diagnostics or config to the UI."""
    def send(method, params, request_id=None):
        if cancel.is_set():
            raise RuntimeError(_CANCELLED)
        data = {'method': method, 'params': params}
        if request_id is not None:
            data['id'] = request_id
        process.stdin.write((json.dumps(data, ensure_ascii=False) + '\n').encode('utf-8'))
        process.stdin.flush()

    def read():
        line = process.stdout.readline(_MAX_LINE + 1)
        if not line or len(line) > _MAX_LINE:
            raise RuntimeError(_FAILURE)
        msg = json.loads(line)
        if 'method' in msg and 'id' in msg:
            # No tool calls, approval prompts, credential requests or interactive UI.
            raise RuntimeError(_ISOLATION)
        if 'error' in msg:
            raise RuntimeError(_error_message(msg['error']))
        if msg.get('method') == 'error' and not msg['params'].get('willRetry'):
            raise RuntimeError(_error_message(msg['params'].get('error')))
        return msg

    def rpc(number, method, params):
        send(method, params, number)
        while True:
            msg = read()
            if msg.get('id') == number:
                return msg['result']

    status('Codex 연결 중')
    rpc(1, 'initialize', {'clientInfo': {'name': 'weekly_report', 'version': '1'},
                          'capabilities': {'experimentalApi': True}})
    send('initialized', {})
    status('로그인 확인 중')
    account = rpc(2, 'account/read', {'refreshToken': False}).get('account')
    if not account:
        raise RuntimeError(_LOGIN)
    if prompt is None:
        # Opening the picker never starts a thread or a billable turn.
        source = {'chatgpt': 'ChatGPT 로그인', 'apiKey': 'OpenAI API 키'}.get(account.get('type'), 'Codex 인증')
        return _options(rpc), source
    # Config tables merge by key. An empty mcp_servers map would leave existing
    # servers active, so disable each one explicitly before thread startup.
    config = rpc(3, 'config/read', {})['config']
    if config.get('web_search') != 'disabled' or any(
            config['features'].get(name) is not False for name in _DISABLED):
        raise RuntimeError(_ISOLATION)
    status('모델 확인 중')
    selected, effort = _select_model(rpc, model)
    disabled_servers = {name: {'enabled': False} for name in config.get('mcp_servers') or {}}
    settings = rpc(4, 'thread/start', {
        'ephemeral': True, 'environments': [], 'runtimeWorkspaceRoots': [],
        'selectedCapabilityRoots': [], 'dynamicTools': [], 'modelProvider': 'openai', 'model': selected,
        'sandbox': 'read-only', 'approvalPolicy': 'never',
        'baseInstructions': _INSTRUCTIONS, 'developerInstructions': _INSTRUCTIONS,
        'config': {'mcp_servers': disabled_servers},
    })
    thread = settings['thread']
    if (thread.get('ephemeral') is not True or thread.get('path') or thread.get('environments') != []
            or settings.get('runtimeWorkspaceRoots') != [] or settings.get('instructionSources') != []
            or settings.get('modelProvider') != 'openai' or settings.get('approvalPolicy') != 'never'
            or settings.get('sandbox') != {'type': 'readOnly', 'networkAccess': False}):
        raise RuntimeError(_ISOLATION)

    # No report text goes to the CLI until the thread isolation is confirmed.
    status(f'{selected} · 요청 전송 중')
    send('turn/start', {'threadId': thread['id'], 'environments': [], 'model': selected, **effort,
                        'input': [{'type': 'text', 'text': prompt}]}, 5)
    parts = {}
    commentary = set()
    while True:
        msg = read()
        event, data = msg.get('method'), msg.get('params', {})
        if data.get('threadId') != thread['id']:
            continue
        if event == 'turn/started':
            status(f'{selected} · 응답 준비 중')
        elif event == 'model/rerouted' and data.get('toModel'):
            selected = data['toModel']
            status(f'{selected} · 모델 전환 중')
        elif event == 'error' and data.get('willRetry'):
            status(f'{selected} · 재연결 중')
        elif event in ('item/started', 'item/completed'):
            item = data['item']
            if item['type'] not in ('agentMessage', 'reasoning', 'userMessage'):
                raise RuntimeError(_ISOLATION)
            if item['type'] != 'agentMessage':
                continue
            key = item['id']
            if item.get('phase') == 'commentary':
                commentary.add(key)
            if event == 'item/completed' and key not in commentary:
                text = item['text']
                previous = ''.join(parts.get(key, []))
                if text.startswith(previous) and len(text) > len(previous):
                    if not parts:
                        status(f'{selected} · 답변 작성 중')
                    emit(text[len(previous):])
                parts[key] = [text]
        elif event == 'item/agentMessage/delta' and data['itemId'] not in commentary:
            if not parts:
                status(f'{selected} · 답변 작성 중')
            parts.setdefault(data['itemId'], []).append(data['delta'])
            emit(data['delta'])
        elif event == 'turn/completed':
            answer = ''.join(''.join(chunks) for key, chunks in parts.items() if key not in commentary)
            if data['turn']['status'] != 'completed' or not answer.strip():
                raise RuntimeError(_error_message(data['turn'].get('error')))
            return answer


def _launch(binary, folder):
    # Leave login storage with the official CLI. Keep any operational logs
    # and SQLite caches in this request's disposable directory.
    state = json.dumps(str(Path(folder).resolve()), ensure_ascii=False)
    command = [str(binary), 'app-server', '--listen', 'stdio://', '--strict-config']
    for option in (*_OPTIONS, 'log_dir=' + state, 'sqlite_home=' + state):
        command.extend(('-c', option))
    return subprocess.Popen(
        command, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )


def _session(prompt, on_delta, cancel, model, on_status):
    if cancel.is_set():
        raise RuntimeError(_CANCELLED)
    binary = _binary()
    if binary is None:
        raise RuntimeError('Codex CLI를 찾을 수 없습니다. 설치 후 앱을 다시 실행하세요.')
    events = queue.SimpleQueue()

    def communicate():
        # Keep both blocking pipe operations off the cancellation loop.
        try:
            result = _request(process, prompt, lambda text: events.put(('delta', text)), model,
                              lambda text: events.put(('status', text)), cancel)
            events.put(('done', result))
        except RuntimeError as error:
            events.put(('error', str(error)))
        except Exception:
            events.put(('error', _FAILURE))

    try:
        with tempfile.TemporaryDirectory(prefix='wr-writing-') as folder, _launch(binary, folder) as process:
            worker = threading.Thread(target=communicate, daemon=True)
            worker.start()
            deadline = time.monotonic() + (_CATALOG_TIMEOUT if prompt is None else _TIMEOUT)
            try:
                while not cancel.is_set():
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Codex 응답 시간이 초과되었습니다. 다시 시도하세요.')
                    try:
                        kind, text = events.get(timeout=.1)
                    except queue.Empty:
                        continue
                    if cancel.is_set():
                        raise RuntimeError(_CANCELLED)
                    if kind == 'done':
                        return text
                    if kind == 'error':
                        raise RuntimeError(text)
                    if kind == 'status':
                        if on_status:
                            on_status(text)
                    else:
                        on_delta(text)
                raise RuntimeError(_CANCELLED)
            finally:
                if process.poll() is None:
                    process.kill()
                worker.join(timeout=2)
    except OSError:
        raise RuntimeError(_FAILURE) from None


def list_models(stop: threading.Event, *, on_auth=None) -> list[tuple[str, str]]:
    """Return account-visible (model, display name) pairs without sending any text."""
    items, source = _session(None, None, stop, None, None)
    if on_auth:
        on_auth(source)
    return items


def run(prompt: str, on_delta: Callable[[str], None], cancel: threading.Event,
        model: str | None = '', *, on_status: Callable[[str], None] | None = None) -> str:
    return _session(prompt, on_delta, cancel, model, on_status)
