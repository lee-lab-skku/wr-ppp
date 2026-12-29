"""Optional native writing assistant. Only the Tk thread reads or edits the form."""
from __future__ import annotations

from difflib import SequenceMatcher
import json
from pathlib import Path
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import ai_accounts, ai_chatgpt, ai_document as doc, ai_writing, core, via
from .ai_accounts import PROVIDERS


PROMPTS = (
    ('문장 다듬기', '핵심 내용과 수치를 유지하면서 간결한 연구 보고서 문체로 다듬어 줘.', False),
    ('요약 초안 작성', '이번 주의 핵심 결과와 의미를 세 문장 이내로 요약해서 요약란에 넣어 줘.', True),
    ('2쪽 이내로 줄이기', '보고서가 A4 두 쪽 안에 들어가도록 중복을 줄이고 핵심 근거와 수치는 남겨 줘.', True),
    ('그림과 표 정리', '본문 흐름에 맞게 그림을 배치하고 설명과 표 제목을 간결하게 다듬어 줘.', True),
)


def _models(name, stop, messages, account):
    try:
        provider = PROVIDERS[name]
        if not provider.detect():
            raise RuntimeError(ai_accounts.missing(name))
        auth = []
        options = {'account': account} if name in ai_accounts.KEYS else {}
        items = provider.list_models(stop, on_auth=auth.append, **options)
        messages.put((items, auth[0] if auth else 'CLI 설치 확인', ''))
    except RuntimeError as error:
        messages.put(([], '', str(error)))
    except Exception:
        messages.put(([], '', '모델 목록을 가져오지 못했습니다. 연결을 확인해 주세요.'))


def _worker(provider, model, prompt, stop, messages, account):
    """Keep subprocess I/O away from Tcl and detach cancelled request queues."""
    try:
        options = {'account': account} if account is not None else {}
        answer = provider.run(prompt, lambda text: messages.put(('part', text)), stop, model=model, **options,
                              on_status=lambda stage: messages.put(('status', stage)))
        messages.put(('done', answer))
    except Exception as error:
        messages.put(('error', str(error) or 'AI 연결을 확인하세요.'))


def _text(parent, theme, **kwargs):
    return tk.Text(parent, width=1, height=1, wrap='word', font=theme.body, borderwidth=0,
                   highlightthickness=0, spacing2=3, exportselection=False, **via.text_colors(), **kwargs)


def _scroll_text(parent, theme):
    area = ttk.Frame(parent)
    area.pack(fill='both', expand=True)
    text = _text(area, theme, padx=4, pady=4)
    scroll = ttk.Scrollbar(area, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    text.pack(fill='both', expand=True)
    return text


class AiPanel(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, style='Card.TFrame', padding=(14, 12))
        self.app = app
        self.provider = tk.StringVar(value=app.config.get('ai_provider', 'ChatGPT'))
        if self.provider.get() not in PROVIDERS:
            self.provider.set('ChatGPT')
        saved = app.config.get('ai_models')
        self.models = {key: saved[key] for key in PROVIDERS
                       if isinstance(saved, dict) and isinstance(saved.get(key), str)}
        self.catalogs = {}
        self.auth = {}
        self.identities = {'ChatGPT': ''}
        self.discovery = self.discovery_timer = None
        self.connection = tk.StringVar()
        self.scope = tk.StringVar(value=doc.SECTION)
        self.include_history = tk.BooleanVar(value=False)
        self.reference = ''
        self.history = []
        self.undo = self.pending = self.request = None
        self.cancel = self.timer = None
        self.question = self.raw = ''
        self._header()
        self._composer()
        self._conversation()
        self.update_theme()
        self._update_scopes()
        self.bind('<Destroy>', self._destroy)

    def _destroy(self, event):
        self._cancel_discovery()
        self.stop()

    def _header(self):
        heading = ttk.Frame(self)
        heading.pack(fill='x', pady=(0, 10))
        ttk.Label(heading, text='✦ AI 작성', style='Assistant.TLabel').pack(side='left')
        ttk.Button(heading, text='×', style='Small.TButton', command=lambda: self.app.toggle_ai(False)).pack(side='right')
        self.options = ttk.Button(heading, text='•••', style='Small.TButton', command=self._open_menu)
        self.options.pack(side='right', padx=6)
        self.menu = tk.Menu(self.options, tearoff=False)
        self.menu.add_command(label='작성 규칙 및 기록 설정…', command=self.settings)
        self.menu.add_command(label='현재 대화 지우기', command=self.clear)
        self.menu.add_command(label='AI 수정 되돌리기', command=self.revert)
        self.menu.add_command(label='AI 계정 관리…', command=self.accounts)
        self.choice = ttk.Combobox(heading, textvariable=self.provider, state='readonly', style='AI.TCombobox',
                                   values=list(PROVIDERS), width=12, font=self.app.theme.body)
        self.choice.pack(side='right')
        self.choice.bind('<<ComboboxSelected>>', self._provider_changed)
        row = ttk.Frame(self)
        row.pack(fill='x', pady=(0, 9))
        ttk.Label(row, text='모델', style='Field.TLabel').pack(side='left')
        self.info = ttk.Button(row, text='연결 정보', style='Small.TButton', command=self.connection_info)
        self.info.pack(side='right')
        self.model_box = ttk.Combobox(row, state='readonly', width=1, style='AI.TCombobox')
        self.model_box.pack(side='left', fill='x', expand=True, padx=7)
        self.model_box.bind('<<ComboboxSelected>>', self._model_changed)
        self._display_models()
        self.plan = ttk.Frame(self)
        self.plan_text = ttk.Label(self.plan, style='Hint.TLabel', width=1)
        self.plan_text.pack(side='left', fill='x', expand=True)
        self.plan_link = ttk.Button(self.plan, style='Tool.TButton')
        self.plan_link.pack(side='right')
        self.rule = ttk.Frame(self, height=1, style='Rule.TFrame')
        self.rule.pack(fill='x')
        self.activity = ttk.Frame(self)
        self.spinner = tk.Canvas(self.activity, width=20, height=20, highlightthickness=0)
        self.spinner.pack(side='left', padx=(0, 7))
        self.spinner.create_oval(3, 3, 17, 17, width=2, tags='ring')
        self.arc = self.spinner.create_arc(3, 3, 17, 17, width=2, extent=112, style='arc')
        self.elapsed = ttk.Label(self.activity, style='Hint.TLabel')
        self.elapsed.pack(side='right', padx=(4, 0))
        self.stage = ttk.Label(self.activity, style='Activity.TLabel', wraplength=210, justify='left')
        self.stage.pack(side='left', fill='x', expand=True)

    def options_for(self, name, items):
        selected = self.models.get(name, '')
        auto = 'CLI 기본 모델' if name == 'Claude Code' else '계정 기본 모델'
        if items and name != 'Claude Code':
            auto = '자동 · ' + items[0][1].removesuffix(' · 기본')
        options = [('', auto), *items]
        if selected and selected not in dict(items):
            options.append((selected, selected + (' (사용 불가)' if items else '')))
        return [key for key, _ in options], [label for _, label in options]

    def _display_models(self):
        name = self.provider.get()
        selected = self.models.get(name, '')
        self.model_ids, labels = self.options_for(name, self.catalogs.get(name, []))
        self.model_box.configure(values=labels)
        self.model_box.current(self.model_ids.index(selected))
        unavailable = name not in self.catalogs and name not in ai_accounts.CLI
        if unavailable and not self.discovery:
            self.model_box.set('연결 후 선택')
        self.model_box.configure(state='disabled' if unavailable or self.cancel or self.pending or self.discovery
                                 else 'readonly')

    def _model_changed(self, event=None):
        index = self.model_box.current()
        if index >= 0:
            self.models[self.provider.get()] = self.model_ids[index]
            self.app.preference(ai_models=self.models.copy(), ai_provider=self.provider.get())
            self._display_models()

    def _cancel_discovery(self):
        if self.discovery:
            self.discovery.set()
            self.discovery = None
        if self.discovery_timer:
            self.after_cancel(self.discovery_timer)
            self.discovery_timer = None

    def _load_models(self, refresh=False):
        name = self.provider.get()
        self._cancel_discovery()
        try:
            if name == 'ChatGPT':
                account = ai_chatgpt.current()
                if self.identities[name] != (account.ref if account else ''):
                    self.reset_identity(name)
                if not account or account.state != 'ready':
                    self._models_ready(name, [], '', ai_accounts.missing(name))
                    return
            elif name in ai_accounts.KEYS and name not in self.identities:
                # Bind once on first use. Reopening the pane must not silently
                # adopt a replacement key from another running instance.
                self.reset_identity(name, PROVIDERS[name].registration_id())
        except RuntimeError as exc:
            self._models_ready(name, [], '', str(exc))
            return
        self._plan_info()
        if not refresh and name in self.catalogs:
            self._models_ready(name, self.catalogs[name], self.auth[name], '')
            return
        self.discovery = threading.Event()
        self._display_models()
        if not self.models.get(name):
            self.model_box.set('기본 모델 확인 중…')
        self.connection.set('연결 상태와 모델 목록을 확인하고 있습니다.')
        self.info.configure(style='Small.TButton')
        messages = queue.SimpleQueue()
        threading.Thread(target=_models, args=(name, self.discovery, messages, self.identities.get(name)),
                         name='report-models').start()

        def poll():
            if messages.empty():
                self.discovery_timer = self.after(75, poll)
                return
            self.discovery_timer = self.discovery = None
            self._models_ready(name, *messages.get_nowait())
        self.discovery_timer = self.after(40, poll)

    def _models_ready(self, name, items, source, error):
        if error:
            self.catalogs.pop(name, None)
            self.auth.pop(name, None)
        else:
            self.catalogs[name] = items
            self.auth[name] = source
            if self.models.get(name) and self.models[name] not in dict(items):
                self.app.status.set('저장한 모델을 사용할 수 없습니다. 다른 모델을 선택하세요.')
        self._display_models()
        self._plan_info(error)
        self.info.configure(style='Warning.Small.TButton' if error and name in ai_accounts.CLI else 'Small.TButton')
        detail = '전송 시 모델 권한 확인' if name == 'Claude Code' else f'텍스트 모델 {len(items)}개'
        self.connection.set(error or f'{source}  ·  {detail}')
        if error and not self.cancel and not self.pending:
            self.app.status.set(error)

    def _plan_info(self, error=''):
        name = self.provider.get()
        self.plan.pack_forget()
        self.info.configure(text='연결 정보' if name in ai_accounts.CLI else '계정 관리')
        if name in ai_accounts.CLI:
            return
        self.plan.pack(before=self.rule, fill='x', pady=(0, 7))
        if name == 'ChatGPT':
            try:
                connected = not error or ai_chatgpt.detect()
            except RuntimeError:
                connected = False
            if connected:
                self.plan_text.configure(text='ChatGPT 플랜 사용 중')
                self.plan_link.configure(text='사용량 관리 ↗', command=ai_accounts.usage)
            else:
                self.plan_text.configure(text='ChatGPT 계정 연결')
                self.plan_link.configure(text=ai_accounts.LOGIN, command=self._connect)
        else:
            self.plan_text.configure(text='API 사용료 별도 부과')
            self.plan_link.configure(text='키 등록' if error else '키 관리', command=self.accounts)

    def _connect(self):
        dialog = self.accounts()
        if dialog and not dialog.stop:
            try:
                account = ai_chatgpt.current()
            except RuntimeError:
                return  # The dialog already reports the storage problem.
            if not account or account.state != 'ready':
                dialog.login(account.ref if account else None)

    def reset_identity(self, name, registration=''):
        self.catalogs.pop(name, None)
        self.auth.pop(name, None)
        if name == 'ChatGPT':
            account = ai_chatgpt.current()
            self.identities[name] = account.ref if account else ''
        elif name in ai_accounts.KEYS:
            self.identities[name] = registration
        self._scope_changed()

    def accounts(self):
        if self.cancel or self.pending:
            self.app.status.set('요청을 마치고 수정안을 검토한 뒤 AI 계정을 변경하세요.')
            return
        self._cancel_discovery()
        return ai_accounts.Accounts(self)

    def accounts_closed(self):
        self._scope_changed()
        self._display_models()
        if self.app.ai_open.get():
            self._load_models()

    def connection_info(self):
        name = self.provider.get()
        if name not in ai_accounts.CLI:
            return self.accounts()
        win = tk.Toplevel(self.app.root)
        win.title('AI 연결 정보')
        win.transient(self.app.root)
        frame = ttk.Frame(win, padding=20)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text=name, style='Title.TLabel').pack(anchor='w')
        ttk.Label(frame, textvariable=self.connection, style='Activity.TLabel',
                  wraplength=412).pack(anchor='w', pady=(6, 14))
        if name == 'Codex':
            auth = ('이 PC의 Codex CLI 로그인으로 계정에서 제공하는 모델을 조회합니다. '
                    '자동을 선택하면 요청할 때 계정의 기본 모델을 사용합니다.')
            command = 'codex login status'
        else:
            auth = ('이 PC의 Claude Code CLI 로그인 또는 환경에 설정된 API 키를 사용합니다. '
                    '표시된 모델의 실제 버전과 접근 권한은 요청할 때 결정됩니다.')
            command = 'claude auth status'
        for line in (auth, '터미널에서 인증 방식 확인    ' + command,
                     '모델을 조회할 때 보고서 내용은 보내지 않습니다. 전송한 요청은 선택한 서비스의 사용량에 포함되며 요금이 발생할 수 있습니다.'):
            ttk.Label(frame, text=line, wraplength=412, justify='left').pack(anchor='w', pady=(0, 12))
        actions = ttk.Frame(frame)
        actions.pack(fill='x')
        ttk.Button(actions, text='모델 새로고침', command=lambda: self._load_models(refresh=True),
                   state='disabled' if self.cancel or self.pending else 'normal').pack(side='left')
        ttk.Button(actions, text='닫기', style='Primary.TButton', command=win.destroy).pack(side='right')
        win.bind('<Escape>', lambda e: win.destroy())
        win.grab_set()

    def _composer(self):
        area = self.composer_area = ttk.Frame(self)
        area.pack(side='bottom', fill='x')
        ttk.Frame(area, height=1, style='Rule.TFrame').pack(fill='x')
        scope = ttk.Frame(area)
        scope.pack(fill='x', pady=(10, 6))
        ttk.Label(scope, text='전송 범위', style='Field.TLabel').pack(side='left')
        self.inspect = ttk.Button(scope, text='내용 확인', style='Small.TButton', command=self.inspect_prompt)
        self.inspect.pack(side='right')
        self.scope_box = ttk.Combobox(scope, textvariable=self.scope, state='readonly', width=1,
                                      style='AI.TCombobox')
        self.scope_box.pack(side='left', fill='x', expand=True, padx=7)
        self.scope_box.bind('<<ComboboxSelected>>', lambda e: self._scope_changed())
        context = ttk.Frame(area)
        context.pack(fill='x', pady=(0, 7))
        self.attach = ttk.Button(context, text='＋ 참고 보고서', style='Small.TButton', command=self.attach_file)
        self.attach.pack(side='left')
        self.remember = ttk.Checkbutton(context, text='이전 대화 포함', variable=self.include_history)
        self.remember.pack(side='right')
        self.attachment = ttk.Frame(area)
        self.attachment_name = ttk.Label(self.attachment, style='Hint.TLabel', width=1)
        self.attachment_name.pack(side='left', fill='x', expand=True)
        ttk.Button(self.attachment, text='제거', style='Tool.TButton', command=self.remove_file).pack(side='right')
        self.input_box = ttk.Frame(area, style='Composer.TFrame', padding=(9, 8))
        self.input_box.pack(fill='x')
        self.composer = _text(self.input_box, self.app.theme, undo=True, padx=3, pady=3)
        self.composer.configure(height=3)
        self.composer.pack(fill='x')
        self.placeholder = ttk.Label(self.composer, text='요청을 입력하세요   ·   Ctrl+Enter 전송', style='Hint.TLabel')
        self.placeholder.place(x=6, y=6)
        self.placeholder.bind('<Button-1>', self._focus_composer)
        self.composer.bind('<Button-1>', self._focus_composer, add='+')
        self.composer.bind('<<Modified>>', self._input_changed)
        self.composer.bind('<Control-Return>', self.send)
        self.composer.bind('<Escape>', lambda event: self.app.toggle_ai(False))
        row = ttk.Frame(self.input_box)
        row.pack(fill='x', pady=(5, 0))
        self.hint = ttk.Label(row, text='Ctrl + Enter로 전송', style='Hint.TLabel', width=1)
        self.hint.pack(side='left', fill='x', expand=True)
        self.send_button = ttk.Button(row, text='전송  ↑', style='Primary.TButton', command=self.send)
        self.send_button.pack(side='right')

    def _focus_composer(self, event=None):
        # The WebView2 preview is not a Tk window. While it holds the Windows keyboard
        # focus, Tk can still record this box as focused and then ignores a plain
        # focus request, even one from a click in the box.
        self.composer.focus_force()

    def _input_changed(self, event):
        if self.composer.edit_modified():
            self.composer.edit_modified(False)
            if self.composer.compare('1.0', '==', 'end-1c'):
                self.placeholder.place(x=6, y=6)
            else:
                self.placeholder.place_forget()

    def _conversation(self):
        self.actions = ttk.Frame(self)
        self.accept = ttk.Button(self.actions, text='적용', style='Primary.TButton', command=self.apply)
        self.accept.pack(side='right')
        ttk.Button(self.actions, text='거절', style='Small.TButton', command=self.reject).pack(side='right', padx=7)
        ttk.Button(self.actions, text='다시 요청', style='Small.TButton', command=self.retry).pack(side='left')
        self.undo_button = ttk.Button(self, text='↶  AI 수정 되돌리기', style='Small.TButton', command=self.revert)
        self.welcome = ttk.Frame(self)
        self.intro = ttk.Label(self.welcome, text='어떤 작업을 도와드릴까요?', style='Heading.TLabel')
        self.tip = ttk.Label(self.welcome, style='Hint.TLabel')
        self.suggestions = ttk.Frame(self.welcome)
        self.suggestions.pack(fill='x')
        for label, template, whole in PROMPTS:
            ttk.Button(self.suggestions, text='↗   ' + label, style='Prompt.TButton',
                       command=lambda t=template, w=whole: self.suggest(t, w))
        self.welcome.bind('<Configure>', self._fit_suggestions)
        self.chat = ttk.Frame(self)
        self.log = _scroll_text(self.chat, self.app.theme)
        self.log.configure(state='disabled')
        self._show_history()

    def update_theme(self):
        for text in (self.composer, self.log):
            text.configure(**via.text_colors())
        self.menu.configure(background=via.SURFACE, foreground=via.INK, disabledforeground=via.MUTED,
                            activebackground=via.SOFT, activeforeground=via.ACCENT)
        self.spinner.configure(bg=via.SURFACE)
        self.spinner.itemconfigure('ring', outline=via.LINE)
        self.spinner.itemconfigure(self.arc, outline=via.ACCENT)
        # Tk keeps the dropdown listbox after its first use.
        for box in (self.choice, self.scope_box, self.model_box):
            popup = f'{box}.popdown.f.l'
            if self.tk.call('winfo', 'exists', popup):
                self.tk.call(popup, 'configure', '-background', via.FIELD, '-foreground', via.INK,
                             '-selectbackground', via.SOFT, '-selectforeground', via.ACCENT)
        family = self.app.theme.body[0]
        bold = (family, -13, 'bold')
        self.log.tag_configure('me', font=bold, foreground=via.MUTED, spacing1=12, spacing3=4)
        self.log.tag_configure('ai', font=bold, foreground=via.ACCENT, spacing1=12, spacing3=4)
        self.log.tag_configure('head', font=bold, spacing1=12, spacing3=5)
        self.log.tag_configure('hint', font=(family, -12), foreground=via.MUTED, spacing1=6, spacing3=6)
        self.log.tag_configure('error', foreground=via.DANGER, spacing1=8)
        diffs = [('old', '#a43243', '#ffecef'), ('new', '#126338', '#e0f7e9')]
        if self.app.theme.dark:
            diffs = [('old', '#ffafbb', '#512b3b'), ('new', '#96efbe', '#163f37')]
        for name, ink, bg in diffs:
            self.log.tag_configure(name, foreground=ink, background=bg)
            self.log.tag_configure(name + '_label', font=bold, foreground=ink, spacing1=7, spacing3=3)

    def _fit_suggestions(self, event):
        compact = event.height < 194
        columns = 2 if event.height < 285 else 1
        self.intro.pack_forget()
        self.tip.pack_forget()
        if event.height >= 126:
            self.intro.pack(before=self.suggestions, anchor='w', pady=(7 if compact else 16, 6))
        if event.height >= 158:
            self.tip.configure(text='문장 선택 후 Ctrl+K로 다듬기' if compact else
                               '문장을 선택하고 Ctrl+K를 누르면\n선택한 부분만 다듬을 수 있어요.')
            self.tip.pack(before=self.suggestions, anchor='w', pady=(0, 6 if compact else 13))
        self.suggestions.columnconfigure(0, weight=1, uniform='prompt')
        self.suggestions.columnconfigure(1, weight=columns - 1, uniform='prompt' if columns == 2 else '')
        for index, button in enumerate(self.suggestions.winfo_children()):
            button.grid(row=index // columns, column=index % columns, sticky='ew',
                        padx=(0, 5 if columns == 2 and index % 2 == 0 else 0), pady=(0, 6))

    def _open_menu(self):
        self.menu.entryconfigure(2, state='normal' if self.undo and not self.pending else 'disabled')
        self.menu.tk_popup(self.options.winfo_rootx(), self.options.winfo_rooty() + self.options.winfo_height())

    def _update_scopes(self):
        options = [doc.SOURCE, doc.QUESTION] if self.app.source else [doc.SELECTION, doc.SECTION, doc.WHOLE, doc.QUESTION]
        self.scope_box.configure(values=options)
        if self.scope.get() not in options:
            self.scope.set(doc.QUESTION if self.app.source else doc.SECTION)
        self._scope_changed()

    def _scope_changed(self):
        self.include_history.set(False)
        self._update_context()

    def _provider_changed(self, event=None):
        self._scope_changed()
        self._load_models()
        self.app.preference(ai_provider=self.provider.get())

    def _scope_label(self):
        key = doc.active_key(self.app)
        if self.scope.get() in (doc.SELECTION, doc.SECTION):
            return self.scope.get() + ' · ' + doc.LABELS.get(key, key)
        return self.scope.get()

    def _recent(self):
        name = self.provider.get()
        identity = self.identities.get(name)
        if name not in ai_accounts.CLI and not identity:
            return []
        return [(item['question'], item['answer']) for item in self.history
                if item['provider'] == name and item['scope'] == self._scope_label()
                and item.get('identity') == identity][-4:]

    def _update_context(self):
        available = bool(self._recent())
        if not available:
            self.include_history.set(False)
        self.remember.configure(state='normal' if available and not self.cancel else 'disabled')
        if not self.cancel:
            self.hint.configure(text=self._scope_label())

    def activate(self):
        if not self.cancel and not self.discovery and not self.pending:
            self._load_models()
        if self.pending:
            self.log.focus_set()
            return
        if not self.cancel and not self.app.source:
            key = doc.active_key(self.app)
            if key != 'LaTeX' and self.app.texts[key].tag_ranges('sel'):
                self.scope.set(doc.SELECTION)
                self._scope_changed()
            elif key == 'LaTeX' or self.scope.get() == doc.SELECTION:
                self.scope.set(doc.QUESTION if key == 'LaTeX' else doc.SECTION)
                self._scope_changed()
        self.composer.after_idle(self._focus_composer)

    def section_changed(self):
        if not self.cancel and not self.pending:
            if self.scope.get() == doc.SELECTION:
                self.scope.set(doc.SECTION)
            if self.scope.get() == doc.SECTION and doc.active_key(self.app) == 'LaTeX':
                self.scope.set(doc.QUESTION)
            self._scope_changed()

    def _content(self, value):
        self.composer.delete('1.0', 'end')
        self.composer.insert('1.0', value)
        self.composer.edit_reset()

    def suggest(self, template, whole=False):
        if self.app.source:
            self.scope.set(doc.SOURCE)
        elif whole:
            self.scope.set(doc.WHOLE)
        elif self.scope.get() == doc.QUESTION:
            self.scope.set(doc.SECTION)
        self._scope_changed()
        self._content(template)
        self._focus_composer()

    def _line(self, text, tag=''):
        self.log.configure(state='normal')
        self.log.insert('end', text + '\n', tag)
        self.log.configure(state='disabled')

    def _show_chat(self):
        self.welcome.pack_forget()
        self.chat.pack(fill='both', expand=True, pady=6)

    def _show_history(self):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')
        if not self.history:
            self.chat.pack_forget()
            self.welcome.pack(fill='both', expand=True)
        else:
            self._show_chat()
            for item in self.history:
                self._line('나  ·  ' + item['scope'], 'me')
                self._line(item['question'])
                self._line('✦  ' + item['provider'], 'ai')
                self._line(item['answer'])
            self.log.see('end')
        self._update_context()

    def attach_file(self):
        path = filedialog.askopenfilename(parent=self.app.root, title='참고할 이전 보고서 선택',
            filetypes=[('보고서', '*.wr.json *.pdf *.md *.txt *.tex')])
        if path:
            try:
                self.reference = doc.read_reference(path)
            except Exception as exc:
                self.app.status.set('참고 자료를 읽을 수 없습니다. ' + str(exc)[:140])
                return
            self.attachment_name.configure(text=f'{Path(path).name}  ·  {len(self.reference):,}자')
            self.attachment.pack(before=self.input_box, fill='x', pady=(0, 6))
            self._scope_changed()

    def remove_file(self):
        self.attachment.pack_forget()
        self.reference = ''
        self._scope_changed()

    def prepare(self):
        shot = doc.capture(self.app, self.scope.get())
        question = self.composer.get('1.0', 'end-1c').strip()
        rules = doc.GUIDELINES if self.app.config.get('ai_guidelines', True) else ''
        rules = (rules + '\n' + self.app.config.get('ai_rules', '')).strip()
        if shot.scope == doc.WHOLE:
            pages = self.app.preview.page_count_for({**shot.fields, 'figures': shot.figures, 'tables': shot.tables})
            if pages:
                rules += f'\n현재 A4 미리보기 예상 분량은 {pages}쪽입니다. 실제 PDF 분량은 다를 수 있습니다.'
        history = self._recent() if self.include_history.get() else []
        prompt = ai_writing.build_prompt(question, shot.fields, history, reference=self.reference, rules=rules,
                                         figures=shot.figures, tables=shot.tables)
        if len(prompt) > 100000:
            raise ValueError('보낼 내용이 10만 자를 넘습니다. 범위를 줄이거나 참고 보고서를 제거하세요.')
        return shot, question, prompt

    def inspect_prompt(self):
        try:
            shot, _, prompt = self.prepare()
        except Exception as exc:
            self.app.status.set(str(exc))
            return
        window = tk.Toplevel(self.app.root)
        window.title('전송 내용 확인')
        window.transient(self.app.root)
        window.geometry('690x560')
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill='both', expand=True)
        model = self.models.get(self.provider.get()) or '기본 모델'
        ttk.Label(frame, text=f'{self.provider.get()}   ·   {model}   ·   {shot.label}   ·   {len(prompt):,}자',
                  style='Heading.TLabel').pack(anchor='w', pady=(0, 6))
        ttk.Label(frame, text='전송 버튼을 누르면 아래 요청이 선택한 AI 서비스로 전달됩니다.',
                  style='Hint.TLabel').pack(anchor='w', pady=(0, 8))
        ttk.Button(frame, text='닫기', command=window.destroy).pack(side='bottom', anchor='e', pady=(10, 0))
        tabs = ttk.Notebook(frame)
        tabs.pack(fill='both', expand=True)
        data = ai_writing.request_data(prompt)
        summary = ['요청', data['question'] or '(아직 입력하지 않음)']
        for key, value in data['fields'].items():
            summary += ['', doc.LABELS.get(key, key), value or '(비어 있음)']
        for label, key in [('그림 설명과 위치', 'figures'), ('표', 'tables'), ('이전 대화', 'history'),
                           ('참고 보고서', 'reference'), ('작성 규칙', 'rules')]:
            if data.get(key):
                value = data[key]
                summary += ['', label, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)]
        for label, value in [('전송 자료', '\n'.join(summary)), ('전체 요청문', prompt)]:
            page = ttk.Frame(tabs, padding=(0, 10))
            tabs.add(page, text=label)
            text = _scroll_text(page, self.app.theme)
            text.insert('1.0', value)
            text.configure(state='disabled')
        window.grab_set()

    def _running(self, active):
        self.app.ai_toggle.configure(text='✦ AI 작업 중' if active else '✦ AI 작성')
        for widget in (self.choice, self.scope_box):
            widget.configure(state='disabled' if active else 'readonly')
        self.model_box.configure(state='disabled' if active or self.discovery else 'readonly')
        for widget in (self.inspect, self.attach, self.options, self.undo_button):
            widget.configure(state='disabled' if active else 'normal')
        self.send_button.configure(text='중지' if active else '전송  ↑',
                                   style='Danger.TButton' if active else 'Primary.TButton',
                                   command=self.stop if active else self.send)
        self._update_context()
        if active:
            self.started = time.monotonic()
            self.stage.configure(text=self.provider.get() + ' 연결 중')
            self.activity.pack(before=self.rule, fill='x', pady=(0, 9))
            self.hint.configure(text='응답 대기 중')
            self._tick()
        else:
            self.activity.pack_forget()

    def _tick(self):
        seconds = time.monotonic() - self.started
        self.spinner.itemconfigure(self.arc, start=-int(seconds * 300) % 360)
        self.elapsed.configure(text='{}:{:02d}'.format(*divmod(int(seconds), 60)))

    def send(self, event=None):
        if self.cancel:
            return 'break'
        if self.pending:
            self.app.status.set('현재 제안을 적용하거나 거절한 뒤 전송하세요.')
            return 'break'
        try:
            shot, question, prompt = self.prepare()
            if not question:
                raise ValueError('보낼 질문을 입력하세요. Ctrl+Enter로 전송할 수 있습니다.')
            provider = PROVIDERS[self.provider.get()]
            if not provider.detect():
                raise ValueError(ai_accounts.missing(self.provider.get()))
            self.request_identity = self.identities.get(self.provider.get())
            if self.provider.get() not in ai_accounts.CLI and not self.request_identity:
                raise ValueError(ai_accounts.missing(self.provider.get()))
            model = self.models.get(self.provider.get(), '')
            items = self.catalogs.get(self.provider.get())
            if model and items and model not in dict(items):
                raise ValueError('저장한 모델을 사용할 수 없습니다. 다른 모델을 선택하세요.')
        except Exception as exc:
            self.app.status.set(str(exc))
            return 'break'
        self._content('')
        self.request, self.question, self.raw = shot, question, ''
        self.cancel = threading.Event()
        self.messages = queue.SimpleQueue()
        self._running(True)
        self._show_chat()
        self._line('나  ·  ' + shot.label, 'me')
        self._line(question)
        label = dict(items or []).get(model, model).removesuffix(' · 기본')
        self._line('✦  ' + self.provider.get() + ('  ·  ' + label if label else ''), 'ai')
        self.log.mark_set('answer', 'end-1c')
        self.log.mark_gravity('answer', 'left')
        self.log.see('end')
        self.app.status.set(f'{self.provider.get()}에 요청했습니다. 응답 중에도 작성할 수 있습니다.')
        threading.Thread(target=_worker, args=(provider, model, prompt, self.cancel, self.messages,
                                               self.request_identity),
                         name='report-assistant').start()
        self.timer = self.after(50, self._poll)
        return 'break'

    def _stream(self, text):
        self.log.configure(state='normal')
        self.log.delete('answer', 'end-1c')
        self.log.insert('end', text)
        self.log.configure(state='disabled')
        self.log.see('end')

    def _poll(self):
        self.timer = None
        changed = False
        while not self.messages.empty():
            kind, value = self.messages.get_nowait()
            if kind == 'status':
                self.stage.configure(text=value)
            elif kind == 'part':
                self.raw += value
                changed = True
            else:
                self.cancel = None
                self._running(False)
                if kind == 'error':
                    self._error(value)
                else:
                    self._complete(value)
                return
        if changed:
            text = ai_writing.visible_text(self.raw)
            self.stage.configure(text='수정안 정리 중' if ai_writing.MARKER in self.raw else '답변 작성 중')
            self.hint.configure(text=f'응답 {len(self.raw):,}자 수신')
            self._stream(text)
        self._tick()
        self.timer = self.after(50, self._poll)

    def _error(self, detail):
        name = self.provider.get()
        if name not in ai_accounts.CLI:
            try:
                if not PROVIDERS[name].detect():
                    self._models_ready(name, [], '', ai_accounts.missing(name))
            except RuntimeError as exc:
                self._models_ready(name, [], '', str(exc))
        self._line('\n' + detail[:800], 'error')
        self.log.see('end')
        self.app.status.set('요청을 완료하지 못했습니다. AI 패널에서 원인을 확인하세요.')
        if not self.composer.get('1.0', 'end-1c').strip():
            self._content(self.question)

    def stop(self):
        if self.cancel:
            self.cancel.set()
            self.cancel = None
            if self.timer:
                self.after_cancel(self.timer)
                self.timer = None
            if not self.winfo_exists():
                return
            self._running(False)
            self._line('\n요청을 중지했습니다.', 'hint')
            self.log.see('end')
            self.app.status.set('요청을 중지했습니다. 보고서 내용은 유지됩니다.')

    def _complete(self, raw):
        shot = self.request
        try:
            reply = ai_writing.parse_reply(raw, shot.fields, figures=shot.figures, tables=shot.tables)
            changes = shot.proposal(reply)
        except Exception as exc:
            self._stream(ai_writing.visible_text(raw))
            self._error('수정안을 읽을 수 없습니다. ' + str(exc))
            return
        answer = reply.answer or '수정안을 확인해 주세요.'
        self._stream(answer + '\n')
        entry = dict(provider=self.provider.get(), scope=shot.label, question=self.question, answer=answer)
        if self.request_identity:
            entry['identity'] = self.request_identity
        self.history.append(entry)
        self.history = self.history[-40:]
        self._update_context()
        if changes:
            self.pending = (shot.document, changes)
            self._compare(changes)
            if self.focus_get() == self.composer:
                self.log.focus_set()
            self.composer_area.pack_forget()
            self.choice.configure(state='disabled')
            self.model_box.configure(state='disabled')
            self.undo_button.pack_forget()
            self.actions.pack(side='bottom', before=self.chat, fill='x', pady=(0, 9))
            self.accept.configure(text='전체 적용' if len(changes) > 1 else '적용', state='normal')
            self.app.status.set('원문과 수정안을 확인하세요. 적용하기 전까지 문서는 바뀌지 않습니다.')
        else:
            self.app.status.set('답변이 도착했습니다.')
            self.log.see('end')
        self.saved()

    def _compare(self, changes):
        start = self.log.index('end-1c')
        for key, pair in changes.items():
            old, new = [doc.describe(key, value) for value in pair]
            if self.request.scope == doc.SELECTION:
                old = self.request.fields['selection']
                new = new[len(self.request.prefix):len(new) - len(self.request.suffix)]
            self._line(doc.LABELS.get(key, key) + '  ·  수정안', 'head')
            tokens = [re.findall(r'\S+|\s+', s) for s in (old, new)]
            matches = SequenceMatcher(None, *tokens).get_opcodes() if max(map(len, tokens)) < 1500 else [
                ('replace', 0, len(tokens[0]), 0, len(tokens[1]))]
            for side, (title, tag) in enumerate((('원문', 'old'), ('제안', 'new'))):
                self._line(title, tag + '_label')
                self.log.configure(state='normal')
                if not tokens[side]:
                    self.log.insert('end', '(비어 있음)', 'hint')
                for op, i, j, k, l in matches:
                    snippet = ''.join(tokens[1][k:l] if side else tokens[0][i:j])
                    self.log.insert('end', snippet, tag if op != 'equal' else '')
                self.log.insert('end', '\n')
                self.log.configure(state='disabled')
        self.log.yview(start)

    def _end_review(self):
        self.actions.pack_forget()
        self.pending = None
        content = self.chat if self.chat.winfo_manager() else self.welcome
        self.composer_area.pack(side='bottom', fill='x', before=content)
        self.choice.configure(state='readonly')
        self.model_box.configure(state='disabled' if self.discovery else 'readonly')

    def _resolve(self, message):
        self._end_review()
        self._line(message, 'hint')
        self.log.see('end')
        self.app.status.set(message)
        if self.undo:
            self.undo_button.pack(side='bottom', before=self.chat, anchor='e', pady=(0, 9))

    def apply(self):
        if not self.pending:
            return
        try:
            document, changes = self.pending
            doc.apply_changes(self.app, document, changes)
        except Exception as exc:
            self.app.status.set(str(exc))
            self._line(str(exc), 'error')
            self.log.see('end')
            return
        self.undo = (document, {k: (new, old) for k, (old, new) in changes.items()})
        if self.request.scope == doc.SELECTION:
            text = self.app.texts[self.request.key]
            replacement = changes[self.request.key][1]
            text.tag_remove('sel', '1.0', 'end')
            text.tag_add('sel', f'1.0+{len(self.request.prefix)}c', f'1.0+{len(replacement)-len(self.request.suffix)}c')
        self._resolve('수정안을 적용했습니다. 파일에 반영하려면 저장하세요.')

    def reject(self):
        self._resolve('수정안을 거절했습니다.')

    def retry(self):
        self._resolve('요청을 수정한 후 다시 전송하세요.')
        self._content(self.question)
        self._focus_composer()

    def revert(self):
        if not self.undo or self.pending:
            return
        try:
            doc.apply_changes(self.app, *self.undo, undo=True)
        except Exception as exc:
            self.app.status.set('되돌릴 수 없습니다. ' + str(exc))
            return
        self.undo = None
        self.undo_button.pack_forget()
        self.app.status.set('마지막 AI 수정을 되돌렸습니다. 파일에 반영하려면 저장하세요.')

    def saved(self):
        report = self.app.form_file or self.app.source
        if report and self.history and self.app.config.get('ai_save_history'):
            try:
                doc.store_history(report, self.history)
            except (OSError, ValueError):
                self.app.status.set('이 PC에 대화 기록을 저장할 수 없습니다.')

    def document_changed(self, reload=True):
        self.stop()
        self._end_review()
        self.undo_button.pack_forget()
        self.undo = self.pending = self.request = None
        self._content('')
        self.remove_file()
        self.scope.set(doc.QUESTION if self.app.source else doc.SECTION)
        self._update_scopes()
        if reload:
            self.history = []
            report = self.app.form_file or self.app.source
            if report and self.app.config.get('ai_save_history'):
                try:
                    self.history = doc.load_history(report)
                except (OSError, ValueError):
                    self.app.status.set('이 보고서의 로컬 대화 기록을 읽을 수 없습니다.')
        self._show_history()

    def clear(self):
        if not messagebox.askyesno('대화 지우기', '이 보고서의 대화와 로컬 대화 기록을 지울까요?',
                                   parent=self.app.root):
            return
        report = self.app.form_file or self.app.source
        if report:
            try:
                doc.store_history(report, [])
            except OSError:
                self.app.status.set('저장된 대화 기록을 지우지 못했습니다.')
                return
        self.history = []
        self.document_changed(reload=False)

    def settings(self):
        window = tk.Toplevel(self.app.root)
        window.title('AI 작성 설정')
        window.transient(self.app.root)
        window.geometry('500x480')
        frame = ttk.Frame(window, padding=18)
        frame.pack(fill='both', expand=True)
        rules = tk.BooleanVar(value=self.app.config.get('ai_guidelines', True))
        remember = tk.BooleanVar(value=self.app.config.get('ai_save_history', False))
        ttk.Label(frame, text='작성 규칙', style='Heading.TLabel').pack(anchor='w')
        ttk.Checkbutton(frame, text='주간 보고서 기본 작성 기준 적용', variable=rules).pack(anchor='w', pady=6)
        ttk.Label(frame, text=doc.GUIDELINES, style='Hint.TLabel', wraplength=450).pack(fill='x')
        ttk.Label(frame, text='추가 규칙 · 매 요청에 포함됩니다', style='Field.TLabel').pack(anchor='w', pady=(14, 4))
        box = via.card(frame, padding=8)
        box.pack(fill='both', expand=True)
        custom = _text(box, self.app.theme)
        custom.pack(fill='both', expand=True)
        custom.insert('1.0', self.app.config.get('ai_rules', ''))
        ttk.Checkbutton(frame, text='이 PC에 보고서별 대화 기록 저장', variable=remember).pack(anchor='w', pady=(12, 4))
        ttk.Label(frame, text='저장한 보고서마다 최근 40개 질문과 답변을 로컬에 평문으로 보관합니다.\n'
                  '기존 기록은 AI 메뉴의 대화 지우기로 삭제할 수 있습니다.', style='Hint.TLabel').pack(anchor='w')
        def save():
            config = dict(self.app.config, ai_guidelines=rules.get(), ai_rules=custom.get('1.0', 'end-1c').strip(),
                          ai_save_history=remember.get(), ai_provider=self.provider.get())
            core.save_config(config)
            self.app.config = config
            self.saved()
            window.destroy()
        ttk.Button(frame, text='설정 저장', style='Primary.TButton',
                   command=lambda: self.app.guarded(save)).pack(anchor='e', pady=(12, 0))
        window.grab_set()
