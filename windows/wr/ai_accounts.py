"""Native provider picker. Secrets stay in the Windows credential store."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from . import ai_api, ai_chatgpt, ai_claude, ai_codex, ai_vault, via

PROVIDERS = {'ChatGPT': ai_chatgpt, 'Codex': ai_codex, 'Claude Code': ai_claude,
             'OpenAI API': ai_api.openai, 'Claude API': ai_api.anthropic}
KEYS = {'OpenAI API': 'openai', 'Claude API': 'anthropic'}
CLI = ('Codex', 'Claude Code')
LOGIN = 'Continue with ChatGPT'


def missing(name):
    if name == 'ChatGPT':
        return 'AI 계정 관리에서 ChatGPT에 로그인하고 플랜 사용을 허용하세요.'
    if name in KEYS:
        return f'AI 계정 관리에서 {name} 키를 등록하세요.'
    return f'{name} 실행 파일을 찾을 수 없습니다. CLI 설치와 PATH를 확인하세요.'


def usage():
    webbrowser.open(ai_chatgpt.USAGE_URL)


def _work(action, stop, messages):
    try:
        result = action(stop, lambda text: messages.put(('status', text)))
        messages.put(('done', result))
    except RuntimeError as exc:
        messages.put(('error', str(exc)))
    except Exception:
        messages.put(('error', '계정을 확인하지 못했습니다. 연결 상태를 확인하고 다시 시도하세요.'))


class Accounts(tk.Toplevel):
    """Manage accounts independently of the report. Commit provider choice explicitly."""

    def __init__(self, panel):
        super().__init__(panel.app.root)
        self.panel = panel
        self.title('AI 계정 관리')
        self.transient(panel.app.root)
        self.resizable(False, False)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.bind('<Escape>', lambda _: self.close())
        self.bind('<Destroy>', self._destroy)
        self.stop = self.timer = None
        self.provider = tk.StringVar(self, panel.provider.get())
        self.message = tk.StringVar(self)
        self.frame = ttk.Frame(self, padding=(22, 18))
        self.frame.pack(fill='both', expand=True)
        ttk.Label(self.frame, text='AI 계정 관리', style='Title.TLabel').pack(anchor='w')
        ttk.Label(self.frame, text='연결 방법과 기본 모델을 선택하세요. 보고서는 전송 버튼을 누를 때만 보냅니다.',
                  style='Hint.TLabel').pack(anchor='w', pady=(4, 16))
        row = ttk.Frame(self.frame)
        row.pack(fill='x')
        self.buttons = []
        for name in PROVIDERS:
            button = ttk.Radiobutton(row, text='Codex CLI' if name == 'Codex' else name, value=name,
                                     variable=self.provider, style='Mode.TRadiobutton', command=self.show)
            button.pack(side='left', expand=True, fill='x', padx=1)
            self.buttons.append(button)
        ttk.Frame(self.frame, height=1, style='Rule.TFrame').pack(fill='x', pady=(12, 16))
        self.page = ttk.Frame(self.frame, width=578, height=184)
        self.page.pack(fill='x')
        self.page.pack_propagate(False)
        model_row = ttk.Frame(self.frame)
        model_row.pack(fill='x', pady=(4, 10))
        ttk.Label(model_row, text='기본 모델', style='Field.TLabel').pack(side='left')
        self.reload = ttk.Button(model_row, text='모델 새로고침', style='Small.TButton', command=self.refresh)
        self.reload.pack(side='right')
        self.model = ttk.Combobox(model_row, state='readonly', style='AI.TCombobox')
        self.model.pack(side='left', fill='x', expand=True, padx=10)
        self.model.bind('<<ComboboxSelected>>', self._model_selected)
        ttk.Frame(self.frame, height=1, style='Rule.TFrame').pack(fill='x', pady=6)
        self.notice = ttk.Label(self.frame, textvariable=self.message, wraplength=570, justify='left',
                                style='Hint.TLabel', width=1)
        self.notice.pack(fill='x', pady=(4, 12))
        actions = ttk.Frame(self.frame)
        actions.pack(fill='x')
        self.apply = ttk.Button(actions, text='기본 AI로 사용', style='Primary.TButton', command=self.choose)
        self.apply.pack(side='right')
        self.dismiss = ttk.Button(actions, text='닫기', command=self.close)
        self.dismiss.pack(side='right', padx=9)
        self.show()
        self.grab_set()

    def _destroy(self, event):
        if event.widget == self:
            if self.stop:
                self.stop.set()
            if self.timer:
                self.after_cancel(self.timer)
            # Release Tcl variables on the UI thread, even when destroyed
            # child widgets are reclaimed later by a worker's GC cycle.
            self.provider = self.message = None

    def close(self):
        if self.stop:
            self.stop.set()
            self.message.set('작업을 중지하고 있습니다…')
        else:
            self.destroy()
            self.panel.accounts_closed()

    def _title(self, text):
        ttk.Label(self.page, text=text, style='Heading.TLabel').pack(anchor='w')

    def _note(self, text):
        ttk.Label(self.page, text=text, style='Hint.TLabel', wraplength=570, justify='left').pack(
            anchor='w', pady=(6, 10))

    def _show_chatgpt(self):
        self._title('ChatGPT 계정')
        active, self.users = ai_chatgpt.accounts()
        if self.users:
            row = ttk.Frame(self.page)
            row.pack(fill='x', pady=(9, 4))
            labels = {'ready': '플랜 사용 가능', 'signed_out': '로그아웃', 'consent': '플랜 사용 미승인'}
            choices = [u.label + '  ·  ' + labels[u.state] for u in self.users]
            self.user = ttk.Combobox(row, state='readonly', values=choices, style='AI.TCombobox')
            self.user.pack(side='left', fill='x', expand=True)
            self.user.current(next(i for i, u in enumerate(self.users) if u.ref == active))
            self.user.bind('<<ComboboxSelected>>', self._switch)
            selected = self.users[self.user.current()]
            if selected.state != 'signed_out':
                ttk.Button(row, text='로그아웃', style='Small.TButton',
                           command=lambda: self.logout(active)).pack(side='left', padx=(8, 0))
        self._note('승인한 ChatGPT 플랜의 사용량 또는 크레딧을 사용합니다. 기존 대화는 가져오지 않습니다.')
        row = ttk.Frame(self.page)
        row.pack(fill='x')
        if self.users:
            ttk.Button(row, text=LOGIN if selected.state != 'ready' else '다시 로그인',
                       command=lambda: self.login(active)).pack(side='left', padx=(0, 7))
        ttk.Button(row, text='다른 계정 추가' if self.users else LOGIN,
                   style='TButton' if self.users else 'Primary.TButton',
                   command=lambda: self.login(None)).pack(side='left')
        ttk.Button(row, text='사용량 관리 ↗', style='Small.TButton', command=usage).pack(side='right')
        self._note('계정을 전환하면 다음 요청부터 선택한 계정에 연결됩니다.' if self.users else
                   '기본 브라우저에서 로그인하고 플랜 사용을 허용한 후 이 창으로 돌아오세요.')

    def _switch(self, event):
        user = self.users[self.user.current()]
        try:
            ai_chatgpt.select(user.ref)
        except RuntimeError as exc:
            self.show(str(exc), error=True)
            return
        self._invalidate()
        self.show('선택한 계정으로 전환했습니다.')

    def _show_key(self):
        name = self.provider.get()
        self._title(name + ' 키')
        stored = ai_vault.exists(KEYS[name])
        self._note('API 사용료는 개인 구독과 별도로 부과됩니다. 키를 등록할 때는 모델 목록만 조회합니다.')
        if stored:
            ttk.Label(self.page, text='이 Windows 계정에 키가 저장되어 있습니다.',
                      style='Activity.TLabel').pack(anchor='w', pady=(0, 7))
        row = ttk.Frame(self.page)
        row.pack(fill='x', pady=6)
        self.key = ttk.Entry(row, show='•', exportselection=False, width=1)
        self.key.pack(side='left', fill='x', expand=True)
        self.key.bind('<Return>', lambda _: self.register())
        ttk.Button(row, text='키 변경' if stored else '키 등록', command=self.register).pack(side='left', padx=(7, 0))
        if stored:
            ttk.Button(row, text='키 삭제', command=self.remove_key, style='Danger.TButton').pack(
                side='left', padx=(7, 0))
        self._note('키는 Windows 사용자 계정에 암호화해 저장합니다. 저장된 키는 다시 표시하지 않습니다.')

    def _show_cli(self):
        name = self.provider.get()
        self._title(name + ' CLI' if name == 'Codex' else name)
        command = 'codex login' if name == 'Codex' else 'claude auth login'
        self._note('이 PC에 설치된 CLI의 기존 로그인 또는 인증 설정을 사용합니다. '
                   '로그인이 필요하면 터미널에서 아래 명령을 실행하고 모델을 새로 고치세요.')
        ttk.Label(self.page, text=command, style='Note.TLabel').pack(fill='x')
        self._note('CLI 인증 설정에 따라 해당 서비스의 사용량이 차감되거나 요금이 발생할 수 있습니다.')

    def show(self, message='', *, error=False):
        for child in self.page.winfo_children():
            child.destroy()
        name = self.provider.get()
        self.model_ids = []
        self.model.set('')
        self.model.configure(values=(), state='disabled')
        self.apply.configure(state='normal')
        self.reload.configure(state='disabled')
        try:
            if name == 'ChatGPT':
                self._show_chatgpt()
            elif name in KEYS:
                self._show_key()
                ref = PROVIDERS[name].registration_id()
                previous = self.panel.identities.get(name)
                if ref != previous:
                    if ref and previous is not None and not messagebox.askyesno(
                            'API 키 변경 확인', f'다른 창에서 {name} 키가 변경되었습니다. 새 키를 사용할까요?', parent=self):
                        raise RuntimeError('새 키를 사용하려면 계정 관리에서 키 변경을 확인하세요.')
                    self.panel.reset_identity(name, ref)
            else:
                self._show_cli()
            ready = PROVIDERS[name].detect()
        except RuntimeError as exc:
            ready, message, error = False, str(exc), True
        if ready:
            self.reload.configure(state='normal')
            if name in self.panel.catalogs:
                self._set_models(self.panel.catalogs[name])
            elif not error:
                self.refresh()
                return
        else:
            self.model.set('연결 후 선택할 수 있습니다')
            self.apply.configure(state='disabled')
        self.notice.configure(foreground=via.DANGER if error else via.MUTED)
        default = missing(name) if name in CLI else '연결한 후 기본 모델을 선택할 수 있습니다.'
        self.message.set(message or self.panel.auth.get(name, '') or default)

    def _set_models(self, items):
        self.model_ids, labels = self.panel.options_for(self.provider.get(), items)
        saved = self.panel.models.get(self.provider.get(), '')
        self.model.configure(values=labels, state='readonly')
        self.model.current(self.model_ids.index(saved))
        self._model_selected()

    def _model_selected(self, event=None):
        name = self.provider.get()
        selected = self.model_ids[self.model.current()]
        available = not selected or selected in dict(self.panel.catalogs.get(name, []))
        self.apply.configure(state='normal' if available else 'disabled')
        if not available:
            self.message.set('저장한 모델을 사용할 수 없습니다. 다른 모델을 선택하세요.')

    def _busy(self, active):
        state = 'disabled' if active else 'normal'
        for button in self.buttons + [self.apply, self.reload]:
            button.configure(state=state)
        if active:
            self.model.configure(state='disabled')
            for item in self.page.winfo_children():
                for child in [item, *item.winfo_children()]:
                    if isinstance(child, (ttk.Button, ttk.Entry)):
                        child.configure(state='disabled')
        self.dismiss.configure(text='중지' if active else '닫기')

    def _start(self, status, action, done):
        if self.stop:
            return
        self.stop = threading.Event()
        self._busy(True)
        self.notice.configure(foreground=via.ACCENT)
        self.message.set(status)
        messages = queue.SimpleQueue()
        threading.Thread(target=_work, args=(action, self.stop, messages), name='report-account').start()

        def poll():
            self.timer = None
            while not messages.empty():
                kind, value = messages.get_nowait()
                if kind == 'status':
                    self.message.set(value)
                    continue
                cancelled = self.stop.is_set()
                self.stop = None
                self._busy(False)
                if kind == 'error':
                    self.show('작업을 중지했습니다.' if cancelled else value, error=True)
                else:
                    done(value)
                return
            self.timer = self.after(65, poll)
        self.timer = self.after(65, poll)

    def _invalidate(self):
        name = self.provider.get()
        self.panel.reset_identity(name)

    def refresh(self):
        name = self.provider.get()
        provider = PROVIDERS[name]
        options = {'account': self.panel.identities[name]} if name in KEYS else {}

        def query(stop, status):
            auth = []
            items = provider.list_models(stop, on_auth=auth.append, **options)
            return items, auth[0] if auth else name

        def done(result):
            items, source = result
            self.panel.catalogs[name] = items
            self.panel.auth[name] = source
            self.show(f'{source}  ·  모델 {len(items)}개')

        self._start('계정과 사용 가능한 모델을 확인하고 있습니다…', query, done)

    def login(self, ref):
        def done(result):
            user, welcome = result
            self._invalidate()
            if welcome:
                messagebox.showinfo('ChatGPT 플랜 연결 완료',
                    '이 앱의 ChatGPT 요청은 플랜 사용량이나 크레딧을 사용합니다. '
                    'ChatGPT 설정에서 사용량과 한도를 관리할 수 있습니다.', parent=self)
            self.show('플랜 사용을 허용하면 AI 작성을 시작할 수 있습니다.' if user.state == 'consent' else '')
        self._start('브라우저에서 로그인을 완료하세요.',
                    lambda stop, status: ai_chatgpt.login(ref, stop, on_status=status), done)

    def logout(self, ref):
        def done(confirmed):
            self._invalidate()
            self.show('로그아웃했습니다.' if confirmed else
                      '이 PC에서 로그아웃했습니다. 원격 해제는 확인하지 못했습니다. ChatGPT 설정에서 확인하세요.',
                      error=not confirmed)
        self._start('연결을 해제하고 있습니다…', lambda stop, _: ai_chatgpt.logout(ref, stop), done)

    def register(self):
        name = self.provider.get()
        key = self.key.get().strip()
        self.key.delete(0, 'end')
        if not key:
            self.message.set('등록할 API 키를 입력하세요.')
            return

        def done(result):
            ref, items = result
            self.panel.reset_identity(name, ref)
            self.panel.catalogs[name] = items
            self.panel.auth[name] = 'API 키 인증'
            self.show('키를 확인하고 Windows 계정에 암호화해 저장했습니다.')
        self._start('모델 목록으로 키를 확인하고 있습니다…',
                    lambda stop, _: PROVIDERS[name].register(key, stop), done)

    def remove_key(self):
        name = self.provider.get()
        if not messagebox.askyesno('키 삭제', f'이 PC에 저장된 {name} 키를 삭제할까요?', parent=self):
            return
        try:
            ai_vault.delete(KEYS[name])
        except RuntimeError as exc:
            self.message.set(str(exc))
            return
        self._invalidate()
        self.show('이 PC에서 API 키를 삭제했습니다.')

    def choose(self):
        name = self.provider.get()
        if self.model_ids:
            self.panel.models[name] = self.model_ids[self.model.current()]
        self.panel.provider.set(name)
        self.panel.app.preference(ai_provider=name, ai_models=self.panel.models.copy())
        self.panel.app.status.set(f'기본 AI 설정 완료  ·  {name}')
        self.close()
