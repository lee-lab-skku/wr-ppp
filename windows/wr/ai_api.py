"""Text-only OpenAI Responses and Anthropic Messages clients for the native writer.

The OAuth client shares the bounded HTTPS transport and Responses event reader.
No CLI login, browser session or environment key is consulted here.
"""
from __future__ import annotations

from contextlib import closing
import http.client
import json
import queue
import re
import socket
import threading
import time
from urllib.parse import urlencode, urlsplit
import uuid

from . import ai_vault


_HOSTS = {'api.openai.com', 'auth.openai.com', 'api.anthropic.com'}
_LIMIT = 4 * 1024 * 1024
_FORMAT = 'AI 서비스가 올바른 응답을 보내지 않았습니다.'
_INCOMPLETE = 'AI 답변이 완료되지 않았습니다. 요청 범위를 줄여 다시 시도하세요.'
_CANCEL = '요청을 중지했습니다.'
_CHANGED = '저장된 API 키가 변경되었습니다. AI 계정 관리에서 사용할 키를 다시 확인하세요.'
_TIMEOUT = 'AI 응답 시간이 초과되었습니다. 연결 상태를 확인하고 다시 시도하세요.'
_CODES = {
    'invalid_grant', 'invalid_client', 'invalid_token', 'invalid_refresh_token', 'token_expired',
    'refresh_token_expired', 'refresh_token_invalidated', 'refresh_token_reused',
    'subscription_sharing_user_not_eligible', 'subscription_sharing_usage_limit_exceeded',
    'subscription_sharing_usage_unavailable', 'subscription_sharing_unsupported_capability',
    'subscription_sharing_invalid_user', 'model_not_found', 'rate_limit_error', 'insufficient_quota',
    'authentication_error', 'permission_error', 'overloaded_error', 'context_length_exceeded',
}


class ApiError(RuntimeError):
    def __init__(self, message, status=0, code=''):
        super().__init__(message)
        self.status = status
        self.code = code


def _failure(status, data):
    # Error messages may quote credentials, prompt fragments or private account details.
    data = data if isinstance(data, dict) else {}
    error = data.get('error', data.get('detail', data))
    code = (error.get('code') or error.get('type')) if isinstance(error, dict) else error
    if not isinstance(code, str) or code not in _CODES:
        code = ''
    if status == 401 or code == 'authentication_error':
        text = '인증에 실패했습니다. AI 계정 관리에서 로그인 또는 API 키를 확인하세요.'
    elif status == 403 or code == 'permission_error':
        text = '접근 권한이 없습니다. 계정과 API 키의 모델 조회 및 사용 권한을 확인하세요.'
    elif status == 429 or code in ('rate_limit_error', 'insufficient_quota'):
        text = 'AI 사용량 또는 요청 한도에 도달했습니다. 사용량과 결제 설정을 확인하세요.'
    elif status == 404 or code == 'model_not_found':
        text = '선택한 모델을 사용할 수 없습니다. 모델 목록을 새로고침하세요.'
    elif status == 413 or code == 'context_length_exceeded':
        text = '입력 내용이 너무 깁니다. 전송 범위를 줄여 주세요.'
    elif status >= 500 or code == 'overloaded_error':
        text = 'AI 서비스가 일시적으로 응답하지 않습니다. 잠시 후 다시 시도하세요.'
    else:
        text = 'AI 요청을 완료하지 못했습니다. 계정과 모델 설정을 확인하세요.'
    return ApiError(text, status, code)


def _check(stop):
    if stop.is_set():
        raise ApiError(_CANCEL)


def _json(raw):
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        raise ApiError(_FORMAT) from None
    if not isinstance(result, dict):
        raise ApiError(_FORMAT)
    return result


def _exchange(url, headers, data, stop, timeout, *, stream=None, on_delta=None, on_status=None):
    """One TLS connection. No redirects, automatic retries or cross-origin credentials."""
    _check(stop)
    try:
        target = urlsplit(url)
        if target.scheme != 'https' or target.netloc not in _HOSTS or target.fragment:
            raise ValueError
    except ValueError:
        raise ApiError('허용되지 않은 AI 서비스 주소입니다.') from None
    path = (target.path or '/') + ('?' + target.query if target.query else '')
    body = data
    if data is not None and not isinstance(data, bytes):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
        headers = {'Content-Type': 'application/json', **headers}
    headers = {'Accept': 'text/event-stream' if stream else 'application/json', **headers}
    deadline = time.monotonic() + timeout
    if timeout <= 0:
        raise ApiError(_TIMEOUT)
    events = queue.SimpleQueue()
    abort = threading.Event()
    sock = None

    def perform():
        nonlocal sock
        try:
            # DNS, TLS and reads can all block. Never send after a cancelled connect.
            with closing(http.client.HTTPSConnection(target.netloc, timeout=timeout)) as conn:
                conn.connect()
                sock = conn.sock
                if abort.is_set() or stop.is_set() or time.monotonic() >= deadline:
                    return
                conn.request('POST' if body is not None else 'GET', path, body=body, headers=headers)
                if stream:
                    events.put(('status', '응답 대기 중'))
                with conn.getresponse() as response:
                    if 300 <= response.status < 400:
                        raise _failure(response.status, {})
                    if not 200 <= response.status < 300:
                        try:
                            detail = _json(response.read(65537))
                        except ApiError:
                            detail = {}
                        raise _failure(response.status, detail)
                    if stream:
                        result = stream(_events(response), lambda chunk: events.put(('part', chunk)))
                    else:
                        raw = response.read(_LIMIT + 1)
                        if len(raw) > _LIMIT:
                            raise ApiError(_FORMAT)
                        result = _json(raw) if raw else {}
            events.put(('done', result))
        except ApiError as error:
            events.put(('error', ApiError(str(error), error.status, error.code)))
        except TimeoutError:
            events.put(('error', ApiError(_TIMEOUT)))
        except Exception:
            events.put(('error', ApiError('AI 서비스에 연결할 수 없습니다. 네트워크 상태를 확인하세요.')))

    threading.Thread(target=perform, daemon=True, name='writing-https').start()
    try:
        while True:
            _check(stop)
            left = deadline - time.monotonic()
            if left <= 0:
                raise ApiError(_TIMEOUT)
            try:
                kind, value = events.get(timeout=min(.08, left))
            except queue.Empty:
                continue
            _check(stop)
            if kind == 'done':
                return value
            if kind == 'error':
                raise value
            if kind == 'part':
                on_delta(value)
            elif on_status:
                on_status(value)
    finally:
        abort.set()
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def request_json(url, headers, stop, *, data=None, timeout=20):
    """GET JSON or POST a JSON dictionary / pre-encoded form. Empty success returns {}."""
    return _exchange(url, headers, data, stop, timeout)


def _events(response):
    """Parse SSE fields, including multiline data, heartbeat comments and CRLF."""
    remaining = 4 * _LIMIT
    parts = []
    while True:
        line = response.readline(_LIMIT + 1)
        remaining -= len(line)
        if remaining < 0 or len(line) > _LIMIT:
            raise ApiError('AI 응답이 너무 큽니다. 전송 범위를 줄여 주세요.')
        if not line:
            return
        line = line.rstrip(b'\r\n')
        if line.startswith(b'data:'):
            parts.append(line[5:].lstrip(b' '))
        elif not line and parts:
            raw = b'\n'.join(parts)
            parts.clear()
            if raw == b'[DONE]':
                return
            if raw:
                yield _json(raw)


def _collect(events, emit, *, claude=False):
    # Deltas are provisional. Never turn a partial stream into a valid edit.
    parts = []
    reason = None
    for event in events:
        kind = event.get('type')
        text = ''
        if kind == 'error':
            raise _failure(0, event)
        if claude:
            if kind == 'content_block_delta':
                delta = event['delta']
                if delta['type'] == 'text_delta':
                    text = delta['text']
            elif kind == 'content_block_start' and event['content_block']['type'] == 'text':
                text = event['content_block'].get('text', '')
            elif kind == 'message_delta':
                reason = event['delta'].get('stop_reason') or reason
            elif kind == 'message_stop':
                if reason != 'end_turn':
                    raise ApiError(_INCOMPLETE)
                break
        elif kind == 'response.output_text.delta':
            text = event['delta']
        elif kind == 'response.failed':
            raise _failure(0, event.get('response'))
        elif kind in ('response.incomplete', 'response.cancelled'):
            raise ApiError(_INCOMPLETE)
        elif kind == 'response.completed':
            result = event.get('response') or {}
            if result.get('status', 'completed') != 'completed':
                raise ApiError(_INCOMPLETE)
            final = ''.join(block['text'] for item in result.get('output', [])
                            if item.get('type') == 'message' and item.get('role') == 'assistant'
                            for block in item.get('content', []) if block.get('type') == 'output_text')
            previous = ''.join(parts)
            if final and final != previous:
                if not final.startswith(previous):
                    raise ApiError(_INCOMPLETE)
                emit(final[len(previous):])
                return final
            break
        if text:
            if not isinstance(text, str):
                raise ApiError(_FORMAT)
            emit(text)
            parts.append(text)
    else:
        raise ApiError(_INCOMPLETE)
    answer = ''.join(parts)
    if not answer.strip():
        raise ApiError('AI 서비스에서 텍스트 답변을 받지 못했습니다.')
    return answer


def stream_responses(url, headers, data, on_delta, stop, *, timeout=180, on_status=None):
    """Stream OpenAI Responses text only. The caller owns authentication and the request body."""
    return _exchange(url, headers, data, stop, timeout, stream=_collect,
                     on_delta=on_delta, on_status=on_status)


def _models(rows, claude):
    # The OpenAI catalog also includes audio, image and embedding models.
    choices = {}
    for row in rows:
        name = row.get('id') if isinstance(row, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,128}', name):
            continue
        if claude:
            if not name.startswith('claude-') or row.get('lifecycle') == 'retired':
                continue
            label = row.get('display_name')
        else:
            if not re.match(r'(?:gpt-(?:4[.o]|[5-9]|[1-9]\d)|o[134])', name) or re.search(
                    r'audio|image|realtime|transcribe|tts|search|embedding|moderation|chat-latest', name):
                continue
            label = None
        choices[name] = label if isinstance(label, str) and label.isprintable() and 0 < len(label) <= 100 else name
    if not choices:
        raise ApiError('이 API 키로 사용할 수 있는 텍스트 모델을 찾지 못했습니다.')
    # Keep service order inside each family, with smaller models first.
    preference = ('haiku', 'sonnet') if claude else ('mini', 'luna', 'terra', 'nano')
    def rank(pair):
        name = pair[0]
        family = next((i for i, token in enumerate(preference) if token in name), len(preference))
        return 'codex' in name, family, bool(re.search(r'-\d{4}-\d{2}-\d{2}$', name))

    return sorted(choices.items(), key=rank)


class _Provider:
    def __init__(self, name, base_url):
        self.name = name
        self.url = base_url
        self.claude = name == 'anthropic'

    def detect(self):
        return ai_vault.exists(self.name)

    def _headers(self, key):
        # Catch a key pasted in the wrong provider's box before any network request.
        if (not isinstance(key, str) or not re.fullmatch(r'sk-[!-~]{1,2048}', key)
                or self.claude != key.startswith('sk-ant-') or key.startswith('sk-ant-oat')):
            raise ApiError('선택한 서비스의 API 키 형식을 확인하세요.')
        if self.claude:
            return {'x-api-key': key, 'anthropic-version': '2026-10-21'}
        return {'Authorization': 'Bearer ' + key}

    @staticmethod
    def _registration(record):
        # Never infer ownership of an older key-only record or rewrite it on read.
        ref = record.get('registration_id')
        if not isinstance(ref, str) or not re.fullmatch(r'[0-9a-f]{32}', ref):
            raise ApiError('API 키 등록 정보를 확인할 수 없습니다. AI 계정 관리에서 키를 다시 등록하세요.')
        return ref

    def registration_id(self):
        record = ai_vault.read(self.name)
        return self._registration(record) if record is not None else ''

    def _saved_headers(self, account):
        # Validate the identity and obtain the key from the same vault snapshot.
        record = ai_vault.read(self.name)
        if record is None:
            raise ApiError('AI 계정 관리에서 API 키를 먼저 등록하세요.')
        if self._registration(record) != account:
            raise ApiError(_CHANGED)
        return self._headers(record.get('key'))

    def _catalog(self, headers, stop):
        query = {}
        rows, seen = [], set()
        deadline = time.monotonic() + 20
        for _ in range(16):
            url = self.url + '/models' + ('?' + urlencode(query) if query else '')
            page = request_json(url, headers, stop, timeout=deadline - time.monotonic())
            if not isinstance(page.get('data'), list):
                raise ApiError(_FORMAT)
            rows.extend(page['data'])
            if not page.get('has_more'):
                return _models(rows, self.claude)
            cursor = page.get('last_id')
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                break
            seen.add(cursor)
            query['after_id' if self.claude else 'after'] = cursor
        raise ApiError('모델 목록을 가져오지 못했습니다. 다시 시도하세요.')

    def register(self, key, stop):
        _check(stop)
        key = key.strip()
        choices = self._catalog(self._headers(key), stop)
        _check(stop)
        ref = uuid.uuid4().hex
        ai_vault.write(self.name, {'key': key, 'registration_id': ref})
        return ref, choices

    def list_models(self, stop, *, account, on_auth=None):
        _check(stop)
        choices = self._catalog(self._saved_headers(account), stop)
        if on_auth:
            on_auth('Anthropic API 키' if self.claude else 'OpenAI API 키')
        return choices

    def run(self, prompt, on_delta, stop, *, account, model='', on_status=None):
        _check(stop)
        if not prompt.strip():
            raise ApiError('보낼 요청을 입력하세요.')
        if on_status:
            on_status('API 키와 모델 확인 중')
        headers = self._saved_headers(account)
        catalog = self._catalog(headers, stop)
        selected = model or catalog[0][0]
        if selected not in dict(catalog):
            raise ApiError('선택한 모델을 사용할 수 없습니다. 모델 목록을 새로고침하세요.')
        if on_status:
            on_status(f'{selected} · 요청 전송 중')
        data = {'model': selected, 'stream': True}
        if self.claude:
            data.update(max_tokens=8192, messages=[{'role': 'user', 'content': prompt}])
            return _exchange(self.url + '/messages', headers, data, stop, 180,
                             stream=lambda events, send: _collect(events, send, claude=True),
                             on_delta=on_delta, on_status=on_status)
        data.update(input=prompt, store=False)
        return stream_responses(self.url + '/responses', headers, data, on_delta, stop, on_status=on_status)


openai = _Provider('openai', 'https://api.openai.com/v1')
anthropic = _Provider('anthropic', 'https://api.anthropic.com/v1')
