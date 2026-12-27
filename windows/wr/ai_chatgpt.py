"""Sign in with ChatGPT for a local open-source app. No CLI or API-key fallback."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
import threading
import time
from urllib.parse import urlencode, urlsplit
import uuid

from . import ai_api, ai_login, ai_vault

_AUTH = 'https://auth.openai.com'
_RESOURCE = 'https://api.openai.com/v1'
_SCOPE = 'chatgpt.tokens.use.direct'
_EXPIRED = {'invalid_grant', 'invalid_refresh_token', 'token_expired', 'refresh_token_expired',
            'refresh_token_invalidated', 'refresh_token_reused'}
_LOGIN = 'AI 계정 관리에서 ChatGPT에 로그인하세요.'
_CONSENT = 'ChatGPT 플랜 사용 권한이 필요합니다. AI 계정 관리에서 사용을 허용하세요.'
_CHANGED = 'ChatGPT 계정이 변경되었습니다. 전송할 계정을 다시 확인하세요.'
_LOCK = threading.Lock()
USAGE_URL = 'https://chatgpt.com/settings/usage'


@dataclass(frozen=True)
class Account:
    ref: str
    label: str
    state: str  # ready, consent, signed_out


def _check(stop):
    if stop.is_set():
        raise RuntimeError('ChatGPT 작업을 취소했습니다.')


@contextmanager
def _transaction():
    """Serialize rotating refresh tokens even with two copies of the app running."""
    with _LOCK:
        try:
            lock = (ai_vault.root() / 'chatgpt.lock').open('a+b')
        except OSError:
            raise RuntimeError('ChatGPT 계정 저장소를 열 수 없습니다.') from None
        with lock:
            if os.name == 'nt':
                import msvcrt
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                except OSError:
                    raise RuntimeError('다른 창에서 ChatGPT 계정을 변경 중입니다. 잠시 후 다시 시도하세요.') from None
            yield  # Closing the descriptor also releases the byte-range lock on process exit.


def _store():
    data = ai_vault.read('chatgpt')
    if data is None:
        return {'active': '', 'accounts': {}}
    if not isinstance(data.get('accounts'), dict) or data.get('active') not in data['accounts']:
        raise RuntimeError('ChatGPT 계정 정보를 읽을 수 없습니다.')
    return data


def _account(data, ref):
    record = data['accounts'][ref]
    state = 'signed_out' if not record.get('access_token') else (
        'ready' if _SCOPE in record.get('scopes', []) else 'consent')
    number = list(data['accounts']).index(ref) + 1
    email = record.get('email') or 'ChatGPT'
    return Account(ref, f'{number}  ·  {email}', state)


def accounts():
    data = _store()
    return data['active'], [_account(data, ref) for ref in data['accounts']]


def current():
    data = _store()
    return _account(data, data['active']) if data['active'] else None


def detect():
    account = current()
    return bool(account and account.state == 'ready')


def login(ref, stop, *, on_status=None):
    """Keep the former active account usable until a verified login succeeds."""
    with _transaction():
        host = ai_vault.read('chatgpt_host')
        if not host:
            host = {'id': uuid.uuid4().urn}
            ai_vault.write('chatgpt_host', host)
        previous = _store()['accounts'].get(ref)
        if ref and not previous:
            raise RuntimeError(_CHANGED)
    _check(stop)
    record = ai_login.authenticate(host['id'], previous, stop, on_status=on_status)
    with _transaction():
        _check(stop)
        data = _store()
        saved = data['accounts']
        if ref and (saved.get(ref) != previous or any(previous[k] != record[k]
                    for k in ('issuer', 'subject', 'client_id'))):
            raise RuntimeError(_CHANGED)
        for key, other in saved.items():
            if other['client_id'] == record['client_id']:
                if other['subject'] != record['subject'] or (ref and key != ref):
                    raise RuntimeError(_CHANGED)
                ref = key
                break
        ref = ref or uuid.uuid4().hex
        enabled = _SCOPE in record['scopes']
        welcome = enabled and not saved.get(ref, {}).get('welcomed')
        record['welcomed'] = enabled or saved.get(ref, {}).get('welcomed', False)
        saved[ref] = record
        data['active'] = ref
        ai_vault.write('chatgpt', data)
        return _account(data, ref), welcome


def select(ref):
    with _transaction():
        data = _store()
        if ref not in data['accounts']:
            raise RuntimeError(_CHANGED)
        data['active'] = ref
        ai_vault.write('chatgpt', data)


def _clear(data, ref):
    item = data['accounts'][ref]
    data['accounts'][ref] = {k: item[k] for k in ('issuer', 'subject', 'email', 'client_id', 'welcomed')
                             if k in item}
    ai_vault.write('chatgpt', data)


def _form(url, params, stop, timeout=15):
    headers = {'Content-Type': 'application/x-www-form-urlencoded'}
    return ai_api.request_json(url, headers, stop, data=urlencode(params).encode('ascii'), timeout=timeout)


def logout(ref, stop):
    """Revoke this registration's renewable session. Always clear local tokens."""
    with _transaction():
        data = _store()
        record = data['accounts'].get(ref)
        if not record:
            raise RuntimeError(_CHANGED)
        try:
            if not record.get('refresh_token'):
                return not record.get('access_token')
            for attempt in range(2):
                try:
                    metadata = ai_api.request_json(_AUTH + '/.well-known/openid-configuration', {}, stop, timeout=6)
                    url = metadata.get('revocation_endpoint')
                    if (metadata.get('issuer') != _AUTH or not isinstance(url, str)
                            or urlsplit(url)[:2] != ('https', 'auth.openai.com')):
                        return False
                    _form(url, {'client_id': record['client_id'], 'token': record['refresh_token'],
                                'token_type_hint': 'refresh_token'}, stop, timeout=6)
                    return True
                except ai_api.ApiError as exc:
                    if (0 < exc.status < 500) or attempt or stop.wait(.5):
                        return False
                except (RuntimeError, ValueError):
                    return False
        finally:
            _clear(data, ref)


def _refresh(data, ref, stop):
    item = data['accounts'][ref]
    if not item.get('refresh_token'):
        raise RuntimeError(_LOGIN)
    _check(stop)
    try:
        # Once rotation starts, persist the successor even if the original
        # writing request is cancelled in another thread.
        tokens = _form(_AUTH + '/api/accounts/oauth/token', {
            'grant_type': 'refresh_token', 'client_id': item['client_id'],
            'refresh_token': item['refresh_token'], 'resource': _RESOURCE}, threading.Event())
    except ai_api.ApiError as exc:
        if exc.code in _EXPIRED:
            _clear(data, ref)
            raise RuntimeError(_LOGIN) from None
        raise RuntimeError('ChatGPT 로그인을 갱신하지 못했습니다. 잠시 후 다시 시도하세요.') from None
    duration = tokens.get('expires_in')
    if (not all(isinstance(tokens.get(k), str) and tokens[k] for k in ('access_token', 'refresh_token'))
            or not isinstance(duration, (int, float)) or duration <= 0
            or str(tokens.get('token_type', 'Bearer')).lower() != 'bearer'):
        raise RuntimeError('ChatGPT 갱신 응답을 확인할 수 없습니다. 다시 로그인하세요.')
    if 'scope' in tokens:
        item['scopes'] = tokens['scope'].split() if isinstance(tokens['scope'], str) else []
    item.update(access_token=tokens['access_token'], refresh_token=tokens['refresh_token'],
                expires_at=time.time() + duration, earliest_refresh_at=tokens.get('earliest_refresh_at'))
    ai_vault.write('chatgpt', data)


def _session(stop, ref=None):
    with _transaction():
        _check(stop)
        data = _store()
        if ref is not None and ref != data['active']:
            raise RuntimeError(_CHANGED)
        ref = data['active']
        record = data['accounts'].get(ref)
        if not record or not record.get('access_token'):
            raise RuntimeError(_LOGIN)
        if _SCOPE not in record.get('scopes', []):
            raise RuntimeError(_CONSENT)
        now = time.time()
        earliest = record.get('earliest_refresh_at') or 0
        if record['expires_at'] <= now + 90 and (not isinstance(earliest, (int, float)) or now >= earliest):
            _refresh(data, ref, stop)
        _check(stop)
        if _SCOPE not in record.get('scopes', []):
            raise RuntimeError(_CONSENT)
        if record['expires_at'] <= time.time():
            raise RuntimeError(_LOGIN)
        return _account(data, ref), {'Authorization': 'Bearer ' + record['access_token']}


def _failure(exc):
    if exc.status == 401 or exc.code == 'subscription_sharing_invalid_user':
        return RuntimeError('ChatGPT 인증을 확인할 수 없습니다. AI 계정 관리에서 다시 로그인하세요.')
    if exc.status == 403 or exc.code == 'subscription_sharing_user_not_eligible':
        return RuntimeError('이 ChatGPT 계정이나 워크스페이스에는 플랜 사용 권한이 없습니다.')
    if exc.status == 429 or exc.code == 'subscription_sharing_usage_limit_exceeded':
        return RuntimeError('ChatGPT 사용 한도에 도달했습니다. 사용량 관리에서 앱과 플랜 한도를 확인하세요.')
    if exc.code == 'subscription_sharing_unsupported_capability':
        return RuntimeError('이 모델은 해당 요청을 지원하지 않습니다. 다른 모델을 선택하세요.')
    if exc.status >= 500 or exc.code == 'subscription_sharing_usage_unavailable':
        return RuntimeError('지금은 ChatGPT 플랜을 사용할 수 없습니다. 잠시 후 다시 시도하세요.')
    return RuntimeError('ChatGPT 요청을 완료하지 못했습니다. 네트워크와 선택한 모델을 확인하세요.')


def _catalog(headers, stop):
    result = ai_api.request_json(_RESOURCE + '/models', headers, stop)
    items = []
    for entry in result.get('models') or []:
        if not isinstance(entry, dict) or entry.get('visibility') != 'list':
            continue
        slug, label = entry.get('slug'), entry.get('display_name')
        if isinstance(slug, str) and slug and 'text' in (entry.get('input_modalities') or ['text']):
            items.append((slug, label if isinstance(label, str) and label else slug))
    if not items:
        raise RuntimeError('ChatGPT 계정에서 선택 가능한 글쓰기 모델을 찾지 못했습니다.')
    return items


def list_models(stop, *, on_auth=None):
    _, headers = _session(stop)
    if on_auth:
        on_auth('ChatGPT 플랜 사용 중')
    try:
        return _catalog(headers, stop)
    except ai_api.ApiError as exc:
        raise _failure(exc) from None


def run(prompt, on_delta, stop, *, model='', on_status=None, account=None):
    status = on_status or (lambda _: None)
    status('ChatGPT 계정 확인 중')
    _, headers = _session(stop, account)
    try:
        status('모델 확인 중')
        choices = _catalog(headers, stop)
        selected = model or choices[0][0]
        if selected not in dict(choices):
            raise RuntimeError('이 계정에서 사용할 수 없는 모델입니다. 모델 목록을 새로 고치세요.')
        _check(stop)
        status(dict(choices)[selected] + ' · 응답 준비 중')
        return ai_api.stream_responses(_RESOURCE + '/responses', headers, {
            'model': selected, 'input': [{'role': 'user', 'content': prompt}],
            'store': False, 'stream': True}, on_delta, stop)
    except ai_api.ApiError as exc:
        raise _failure(exc) from None
