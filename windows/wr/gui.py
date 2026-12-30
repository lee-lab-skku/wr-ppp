from __future__ import annotations

from copy import deepcopy
import csv
import datetime as dt
import io
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import uuid

from . import core, preview_data, via, visual_editor
from .ai_panel import AiPanel
from .live_preview import LivePreview
from report_editor import TEMPLATE
from report_editor.persistence import ConflictError, fingerprint, file_lock


class App(ttk.Frame):
    def __init__(self, root):
        super().__init__(root)
        self.pack(fill='both', expand=True)
        self.root = root
        self.config = core.read_config()
        self.source = None
        self.form_file = None
        self.form_values = {}
        self.form_baseline = {}
        self.form_fingerprint = None
        self.form_tex_fingerprint = None
        self.figures = []
        self.tables = []
        self.pending_figures = {}
        self.jobs = queue.Queue()
        self.visual_updates = queue.Queue()
        self.visual_servers = []
        self.busy = False
        root.protocol('WM_DELETE_WINDOW', self.close)
        width = min(1440, root.winfo_screenwidth() - 60)
        height = min(920, root.winfo_screenheight() - 90)
        root.geometry(f'{width}x{height}')
        root.minsize(900, 700)
        self.dark_mode = tk.BooleanVar(value=self.config.get('dark_mode') is True)
        self.theme = via.Theme(root, self.dark_mode.get())
        header = ttk.Frame(self, padding=(20, 8))
        header.pack(fill='x')
        ttk.Label(header, image=self.theme.logo, style='Logo.TLabel').pack(side='left')
        brand = ttk.Frame(header)
        brand.pack(side='left', padx=12)
        ttk.Label(brand, text='WEEKLY REPORT', style='Caption.TLabel').pack(anchor='w')
        ttk.Label(brand, text='주간 연구 보고서', style='Brand.TLabel').pack(anchor='w')
        self.write_actions = ttk.Frame(header)
        self.view_mode = tk.StringVar(value='split')
        for name, label in [('write', '작성'), ('split', '분할'), ('preview', '미리보기')]:
            ttk.Radiobutton(self.write_actions, text=label, style='Mode.TRadiobutton',
                            variable=self.view_mode, value=name, command=self.change_view).pack(side='left', padx=2)
        self.ai_open = tk.BooleanVar(value=False)
        self.resume_split = False
        self.ai_toggle = ttk.Checkbutton(self.write_actions, text='✦ AI 작성', style='AI.TCheckbutton',
                                         variable=self.ai_open, command=self.toggle_ai)
        self.ai_toggle.pack(side='left', padx=(9, 0))
        ttk.Frame(self.write_actions, width=1, height=24, style='Rule.TFrame').pack(side='left', padx=12)
        self.button(self.write_actions, '저장', self.save_report)
        self.button(self.write_actions, 'PDF 생성', self.build_report, primary=True)
        self.settings_actions = ttk.Frame(header)
        self.button(self.settings_actions, 'AI 계정 관리', lambda: self.ai.accounts())
        self.button(self.settings_actions, '설정 저장', self.save_settings, primary=True)
        ttk.Frame(self, height=1, style='Rule.TFrame').pack(fill='x')

        self.status = tk.StringVar(value='A4에서 본문을 클릭해 수정하세요. 그림을 끌어 옮기거나 다른 그림의 왼쪽·오른쪽에 놓으면 나란히 배치됩니다.')
        footer = ttk.Frame(self, padding=(20, 8))
        footer.pack(side='bottom', fill='x')
        ttk.Label(footer, text='\ue946', font=('Segoe MDL2 Assets', -15),
                  style='Accent.TLabel').pack(side='left', padx=(0, 8))
        message = ttk.Label(footer, textvariable=self.status, style='Hint.TLabel', wraplength=820)
        message.pack(side='left', fill='x', expand=True)
        ttk.Frame(self, height=1, style='Rule.TFrame').pack(side='bottom', fill='x')

        self.tabs = ttk.Notebook(self, style='Rail.TNotebook')
        self.tabs.pack(fill='both', expand=True)
        self.write_tab, self.settings_tab = (ttk.Frame(self.tabs, style='Page.TFrame',
                                                      padding=(18, 14)) for _ in range(2))
        for frame, title, icon in ((self.write_tab, '보고서 작성', 'pencil'),
                                   (self.settings_tab, '설정', 'sliders')):
            self.tabs.add(frame, text=title, image=self.theme.rail_icon(icon), compound='top')
        self.theme.fit_rail(self.tabs)
        self.tabs.bind('<<NotebookTabChanged>>', self.show_actions)
        self.show_actions()
        self.build_writer()
        self.build_settings()
        self.poll_timer = root.after(100, self.poll)
        self.bind('<Destroy>', lambda event: root.after_cancel(self.poll_timer))

    def show_actions(self, event=None):
        for page, actions in ((self.write_tab, self.write_actions), (self.settings_tab, self.settings_actions)):
            if self.tabs.select() == str(page):
                actions.pack(side='right')
            else:
                actions.pack_forget()

    def close(self):
        if self.busy:
            messagebox.showinfo('작업 중', '파일 생성 작업이 끝난 뒤 창을 닫아 주세요.')
            return
        if messagebox.askyesno('종료', '저장하지 않은 편집 내용은 사라집니다. 종료할까요?'):
            self.ai.stop()
            for server in self.visual_servers:
                server.stop()
            self.root.destroy()

    def guarded(self, action):
        try:
            if self.busy:
                raise ValueError('현재 작업이 끝난 뒤 실행하세요.')
            return action()
        except Exception as error:
            messagebox.showerror('확인 필요', str(error), parent=self.root)

    def button(self, frame, text, action, *, primary=False, side='left', gap=8, stretch=False):
        button = ttk.Button(frame, text=text, command=lambda: self.guarded(action),
                            style='Primary.TButton' if primary else 'TButton')
        button.pack(side=side, padx=(gap, 0), fill='x' if stretch else 'none', expand=stretch)
        return button

    def task(self, work, done):
        if self.busy:
            return
        self.busy = True
        self.status.set('작업 중입니다… 창을 닫지 마세요.')
        def worker():
            try:
                self.jobs.put((done, work(), None))
            except Exception as error:
                self.jobs.put((done, None, str(error)))
        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            while True:
                self.apply_visual_values(self.visual_updates.get_nowait())
        except queue.Empty:
            pass
        try:
            done, result, error = self.jobs.get_nowait()
            self.busy = False
            if error:
                self.status.set('작업을 완료하지 못했습니다. 오류 내용을 확인하세요.')
                messagebox.showerror('작업 실패', error, parent=self.root)
            else:
                self.status.set('작업 완료')
                self.guarded(lambda: done(result))
        except queue.Empty:
            pass
        self.poll_timer = self.root.after(100, self.poll)

    def entry(self, frame, label, value='', *, width=20, choose=None):
        ttk.Label(frame, text=label, style='Field.TLabel').pack(anchor='w', pady=(5, 3))
        row = ttk.Frame(frame)
        row.pack(fill='x')
        variable = tk.StringVar(value=value)
        ttk.Entry(row, textvariable=variable, width=width).pack(side='left', fill='x', expand=True)
        if choose:
            self.button(row, '폴더 선택', choose)
        return variable

    def build_writer(self):
        bar = via.card(self.write_tab, padding=(16, 8))
        bar.pack(fill='x', pady=(0, 12))
        actions = ttk.Frame(bar)
        actions.pack(side='right')
        for label, action in [('새 보고서', self.new_report), ('작성 파일 열기', self.open_form),
                              ('기존 .tex 열기', self.open_tex), ('템플릿 복사', self.copy_template),
                              ('브라우저 편집기', self.open_visual_editor)]:
            self.button(actions, label, action)
        self.writer_mode = tk.StringVar()
        self.show_document()
        ttk.Label(bar, text='보고서 작성', style='Title.TLabel').pack(anchor='w')
        ttk.Label(bar, textvariable=self.writer_mode, style='Hint.TLabel', width=1).pack(fill='x')

        self.panes = tk.PanedWindow(self.write_tab, orient='horizontal', bg=via.BG, borderwidth=0,
                                    sashwidth=14, sashcursor='sb_h_double_arrow', opaqueresize=True)
        self.panes.pack(fill='both', expand=True)
        self.writer = ttk.Frame(self.panes, style='Page.TFrame')
        self.preview = LivePreview(self.panes, self)
        self.preview.set_dark(self.theme.dark)
        self.panes.add(self.writer, minsize=380, stretch='always', width=460)
        self.panes.add(self.preview, minsize=340, stretch='always', width=540)
        self.build_info()
        self.build_text_editor()
        self.ai = AiPanel(self.panes, self)
        self.panes.add(self.ai, minsize=318, stretch='never', width=364, hide=True)
        self.panes.bind('<Configure>', self._fit_panes)
        for variable in (*self.fields.values(), self.date, self.serial):
            variable.trace_add('write', lambda *_: self.preview.refresh())
        self.editor_tabs.bind('<<NotebookTabChanged>>', self.section_changed)
        self.preview_jump = None

    def change_view(self):
        self.resume_split = False
        if self.view_mode.get() == 'split' and self.ai_open.get() and self.panes.winfo_width() < 1070:
            self.ai_open.set(False)
        self._show_panes()

    def _show_panes(self):
        mode = self.view_mode.get()
        self.panes.paneconfigure(self.writer, hide=mode == 'preview')
        self.panes.paneconfigure(self.preview, hide=mode == 'write')
        self.panes.paneconfigure(self.ai, hide=not self.ai_open.get())

    def _fit_panes(self, event=None):
        # A narrow window can show either editor alongside AI, and returns to
        # the original split when space permits or the assistant closes.
        narrow = self.ai_open.get() and self.panes.winfo_width() < 1070
        if narrow and self.view_mode.get() == 'split':
            self.view_mode.set('write')
            self.resume_split = True
        elif not narrow and self.resume_split:
            self.view_mode.set('split')
            self.resume_split = False
        elif event is not None:
            return
        self._show_panes()

    def toggle_ai(self, opened=None):
        if opened is not None:
            self.ai_open.set(opened)
        self._fit_panes()
        if self.ai_open.get():
            self.ai.activate()
        elif self.view_mode.get() != 'preview':
            list(self.texts.values())[self.editor_tabs.index('current')].focus_set()
        return 'break'

    def ask_from_preview(self, message):
        # A4 edits and this shortcut arrive on the same ordered message queue.
        section = message.get('section')
        if self.source or section not in ('abstract', 'progress', 'problems', 'plans'):
            return
        text = self.texts['abstract' if section == 'abstract' else section.title()]
        value = text.get('1.0', 'end-1c')
        start, end = message.get('start'), message.get('end')
        if (message.get('before') != value or type(start) is not int or type(end) is not int
                or not 0 <= start <= end <= len(value)):
            return
        self.jump_to_section(section, focus=False)
        text.tag_remove('sel', '1.0', 'end')
        if start != end:
            text.tag_add('sel', f'1.0+{start}c', f'1.0+{end}c')
            text.see('sel.first')
        self.after_idle(lambda: self.toggle_ai(True))

    def build_info(self):
        info = via.card(self.writer, padding=(14, 10))
        info.pack(fill='x', pady=(0, 12))
        heading = ttk.Frame(info)
        heading.pack(fill='x')
        ttk.Label(heading, text='기본 정보', style='Heading.TLabel').pack(side='left')
        self.info_toggle = ttk.Button(heading, text='접기', style='Small.TButton', command=self.toggle_info)
        self.info_toggle.pack(side='right')
        self.here = tk.BooleanVar()
        ttk.Checkbutton(heading, text='원본 폴더에 PDF 저장', variable=self.here).pack(side='right', padx=10)
        self.details = ttk.Frame(info)
        self.details.pack(fill='x')
        self.fields = {}
        for row, specs in enumerate(((('title', '제목', 2), ('author', '작성자', 1)),
                                     (('project', '프로젝트 / 팀', 1), ('date', '날짜', 1),
                                      ('serial', '일련번호 (빈칸 자동)', 1)))):
            col = 0
            for key, label, span in specs:
                field = ttk.Frame(self.details)
                field.grid(row=row, column=col, columnspan=span, sticky='ew', padx=(8 if col else 0, 0))
                self.details.columnconfigure(col, weight=1, uniform='field')
                self.fields[key] = self.entry(field, label, width=1)
                col += span
        self.date = self.fields.pop('date')
        self.serial = self.fields.pop('serial')
        self.reset_metadata()

    def reset_metadata(self):
        # The date selects the week whose number is used, so neither value may
        # carry over from the report that was open before.
        self.default_date = dt.date.today().isoformat()
        self.date.set(self.default_date)
        self.serial.set('')

    def toggle_info(self):
        if self.details.winfo_manager():
            self.details.pack_forget()
            self.info_toggle.configure(text='펼치기')
        else:
            self.details.pack(fill='x')
            self.info_toggle.configure(text='접기')

    def build_text_editor(self):
        editor = via.card(self.writer, padding=(12, 10))
        editor.pack(fill='both', expand=True)
        files = ttk.Frame(editor)
        files.pack(side='bottom', fill='x', pady=(10, 0))
        self.button(files, '그림 추가', self.add_figure, gap=0)
        self.button(files, '표 추가 (CSV)', self.add_table)
        self.button(files, '첨부 목록', self.manage_attachments)
        self.count = ttk.Label(files, style='Hint.TLabel')
        self.count.pack(side='right')
        self.format_bar = ttk.Frame(editor)
        self.format_bar.pack(fill='x')
        for title, marker in [('제목', '## '), ('굵게', '**'), ('기울임', '*'), ('목록', '- '), ('수식', '$')]:
            ttk.Button(self.format_bar, text=title, style='Tool.TButton',
                       command=lambda m=marker: self.apply_markdown(m)).pack(side='left', padx=(0, 3))
        ttk.Button(self.format_bar, text='LaTeX 변환', style='Tool.TButton',
                   command=lambda: self.guarded(self.preview_latex)).pack(side='right')
        self.latex_hint = ttk.Label(editor, style='Hint.TLabel')
        self.editor_tabs = ttk.Notebook(editor)
        self.editor_tabs.pack(fill='both', expand=True, pady=(8, 0))
        self.texts = {}
        for key in ('abstract', 'Progress', 'Problems', 'Plans', 'LaTeX'):
            frame = ttk.Frame(self.editor_tabs, padding=(0, 10, 0, 0))
            self.editor_tabs.add(frame, text='요약' if key == 'abstract' else key)
            text = tk.Text(frame, wrap='word', undo=True, width=1, height=8, exportselection=False,
                           font=('Consolas', -15) if key == 'LaTeX' else self.theme.editor,
                           padx=14, pady=12, spacing2=3, spacing3=4, borderwidth=0,
                           highlightthickness=1, **via.text_colors())
            scroll = ttk.Scrollbar(frame, command=text.yview)
            text.configure(yscrollcommand=scroll.set)
            scroll.pack(side='right', fill='y')
            text.pack(fill='both', expand=True)
            self.texts[key] = text
            text.bind('<<Modified>>', self.text_changed)
            text.bind('<Control-k>', lambda event: self.toggle_ai(True))

    def current_section(self):
        key = list(self.texts)[self.editor_tabs.index('current')]
        return key.lower() if key != 'LaTeX' else ''

    def jump_to_section(self, section, *, focus=True):
        if self.source or section not in ('abstract', 'progress', 'problems', 'plans'):
            return
        if focus and self.view_mode.get() == 'preview':
            self.view_mode.set('split')
            self.change_view()
        key = 'abstract' if section == 'abstract' else section.title()
        # A click on a continuation page should leave that page in view.
        if self.current_section() != section:
            self.preview_jump = section
        self.editor_tabs.select(list(self.texts).index(key))
        if focus:
            self.texts[key].focus_set()

    def section_changed(self, event=None):
        self.ai.section_changed()
        if self.current_section() and not self.source:
            self.latex_hint.pack_forget()
            self.format_bar.pack(before=self.editor_tabs, fill='x')
        else:
            self.format_bar.pack_forget()
            self.latex_hint.configure(text='LaTeX 원본 편집 중 · 입력 폼은 적용되지 않습니다.' if self.source
                                      else '변환 결과입니다. 저장할 때 입력한 본문에서 다시 생성합니다.')
            self.latex_hint.pack(before=self.editor_tabs, anchor='w')
        self.update_count()
        self.preview.refresh(delay=0, follow=self.current_section() != self.preview_jump)
        self.preview_jump = None

    def update_count(self):
        text = list(self.texts.values())[self.editor_tabs.index('current')]
        self.count.configure(text=f"{len(text.get('1.0', 'end-1c')):,}자")

    def text_changed(self, event):
        if event.widget.edit_modified():
            event.widget.edit_modified(False)
            self.update_count()
            self.preview.refresh()

    def apply_markdown(self, marker):
        if not self.current_section() or self.source:
            return
        text = list(self.texts.values())[self.editor_tabs.index('current')]
        selected = text.tag_ranges('sel')
        start, end = selected or (text.index('insert'), text.index('insert'))
        # Ctrl+A on Windows includes Tk's synthetic terminal newline.
        if text.compare(end, '>', 'end-1c'):
            end = text.index('end-1c')
        block = marker.endswith(' ')
        if block:
            start = text.index(f'{start} linestart')
        content = text.get(start, end)

        def format_line(line):
            # Inline Markdown cannot span lines. Keep blank lines, indentation
            # and trailing spaces (Markdown hard breaks) outside the markers.
            body = line.strip()
            if selected and not body:
                return line
            if block:
                return marker + line
            leading, trailing = len(line) - len(line.lstrip()), len(line.rstrip())
            return line[:leading] + marker + body + marker + line[trailing:]

        replacement = '\n'.join(format_line(line) for line in content.split('\n'))
        if replacement == content:
            return
        text.edit_separator()
        text.replace(start, end, replacement)
        text.edit_separator()
        offset = len(replacement)
        if not block and replacement.endswith(marker):
            offset -= len(marker)
        text.mark_set('insert', f'{start}+{offset}c')
        text.focus_set()

    def show_document(self):
        # Keep the filename and source-mode warning visible even with a long path.
        path = self.source or self.form_file
        title = 'Weekly Report · 주간 연구 보고서'
        self.root.title(f'{title} — {path}' if path else title)
        if self.source:
            self.writer_mode.set(f'LaTeX 원본 · 입력 폼 미적용  |  {self.source.name}')
        else:
            self.writer_mode.set(self.form_file.name if self.form_file else '입력 화면으로 작성 중')

    def new_report(self):
        if not messagebox.askyesno('새 보고서', '현재 편집 내용을 닫고 새 보고서를 작성할까요? 저장하지 않은 내용은 사라집니다.'):
            return
        self.preview.reset_document()
        self.reset_metadata()
        self.source = self.form_file = None
        self.form_values = {}
        self.form_fingerprint = self.form_tex_fingerprint = None
        self.figures, self.tables, self.pending_figures = [], [], {}
        for variable in self.fields.values():
            variable.set('')
        for text in self.texts.values():
            text.delete('1.0', 'end')
        self.show_document()
        self.editor_tabs.select(0)
        self.ai.document_changed()

    def values(self):
        return {**deepcopy(self.form_values), **self.preview_values()}

    def preview_values(self):
        # Keep extra saved fields out of the WebView and isolate the worker
        # from any attachment changes made while it is reading images.
        return {**{k: v.get() for k, v in self.fields.items()},
                **{k: self.texts[k].get('1.0', 'end-1c') for k in ('abstract', 'Progress', 'Problems', 'Plans')},
                'figures': deepcopy(self.figures), 'tables': deepcopy(self.tables)}

    def open_form(self):
        name = filedialog.askopenfilename(filetypes=[('작성 데이터', '*.wr.json')])
        if not name:
            return
        values = json.loads(Path(name).read_text(encoding='utf-8'))
        self.preview.reset_document()
        self.reset_metadata()
        self.form_file, self.source = Path(name), None
        self.form_values = deepcopy(values)
        self.form_fingerprint = fingerprint(self.form_file)
        self.form_tex_fingerprint = fingerprint(self.form_file.with_suffix('.tex'))
        for k, variable in self.fields.items():
            variable.set(values.get(k, ''))
        for key in ('abstract', 'Progress', 'Problems', 'Plans'):
            self.texts[key].delete('1.0', 'end')
            self.texts[key].insert('1.0', values.get(key, ''))
        self.figures, self.tables = values.get('figures', []), values.get('tables', [])
        self.pending_figures = {}
        self.form_baseline = deepcopy(self.values())
        self.show_document()
        self.editor_tabs.select(0)
        self.ai.document_changed()

    def open_tex(self):
        name = filedialog.askopenfilename(filetypes=[('LaTeX', '*.tex')])
        if name:
            source = Path(name)
            contents = source.read_text(encoding='utf-8-sig')
            if not contents.strip():
                raise ValueError(
                    '선택한 .tex 파일이 비어 있습니다(0바이트). 다른 원본이나 백업 파일을 선택하세요.'
                )
            self.preview.reset_document()
            self.reset_metadata()
            self.source, self.form_file = source, None
            self.texts['LaTeX'].delete('1.0', 'end')
            self.texts['LaTeX'].insert('1.0', contents)
            self.show_document()
            self.editor_tabs.select(4)
            self.ai.document_changed()
            self.section_changed()

    def copy_template(self):
        name = filedialog.asksaveasfilename(initialfile='main.tex', defaultextension='.tex')
        if name:
            core.atomic_write(name, (core.ROOT / 'template.tex').read_bytes())
            self.preview.reset_document()
            self.reset_metadata()
            self.source, self.form_file = Path(name), None
            self.texts['LaTeX'].delete('1.0', 'end')
            self.texts['LaTeX'].insert('1.0', self.source.read_text(encoding='utf-8'))
            self.show_document()
            self.editor_tabs.select(4)
            self.ai.document_changed()
            self.section_changed()

    def save_report(self):
        self.preview.host.drain_messages()
        if self.source:
            contents = self.texts['LaTeX'].get('1.0', 'end-1c')
            if not contents.strip():
                raise ValueError('빈 내용으로 기존 .tex 파일을 덮어쓸 수 없습니다.')
            core.atomic_write(self.source, contents)
            self.status.set('저장했습니다: ' + str(self.source))
            return self.source
        if not self.form_file:
            name = filedialog.asksaveasfilename(initialfile='report.wr.json', defaultextension='.wr.json', filetypes=[('작성 데이터', '*.wr.json')])
            if not name:
                return None
            self.form_file = Path(name)
            self.form_fingerprint = fingerprint(self.form_file)
            self.form_tex_fingerprint = fingerprint(self.form_file.with_suffix('.tex'))
        for relative, file in self.pending_figures.items():
            target = self.form_file.parent / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
        self.pending_figures.clear()
        values = self.values()
        # Form-generated sources have their own name and never overwrite an existing main.tex.
        source = self.form_file.with_suffix('.tex')
        with file_lock(self.form_file):
            if fingerprint(self.form_file) != self.form_fingerprint or fingerprint(source) != self.form_tex_fingerprint:
                raise ConflictError('다른 편집기에서 변경됐습니다. 현재 입력을 보관하고 폼을 다시 여세요.')
            self.form_fingerprint, self.form_tex_fingerprint = visual_editor.save_form(
                self.form_file, values, self.config.get('allow_user_styles', False))
        self.form_values = deepcopy(values)
        self.form_baseline = deepcopy(self.values())
        self.show_document()
        self.ai.saved()
        self.preview.refresh()
        self.status.set('저장했습니다: ' + str(source))
        return source

    def preview_latex(self):
        if self.source:
            raise ValueError('기존 .tex 편집 모드에서는 이미 LaTeX 원본을 편집하고 있습니다.')
        generated = core.form_source(self.values(), self.config.get('allow_user_styles', False))
        self.texts['LaTeX'].delete('1.0', 'end')
        self.texts['LaTeX'].insert('1.0', generated)
        self.editor_tabs.select(4)
        self.status.set('Markdown을 LaTeX로 변환했습니다. 저장·PDF 생성 때도 자동으로 다시 변환됩니다.')

    def open_visual_editor(self):
        if self.source:
            raise ValueError('시각 편집기는 작성 데이터(.wr.json) 모드에서 사용할 수 있습니다.')
        source = self.save_report()
        if not source:
            return
        template = TEMPLATE
        if not template.is_file():
            raise ValueError('시각 편집기 파일을 찾을 수 없습니다: ' + str(template))
        for existing in self.visual_servers:
            existing.stop()
        self.visual_servers.clear()
        form_path = self.form_file.resolve()
        server = visual_editor.VisualEditorServer(
            self.form_file, template,
            on_save=lambda values: self.visual_updates.put((form_path, values, server.backend.expected, server.backend.tex_expected)),
            allow_user_styles=self.config.get('allow_user_styles', False),
        )
        self.visual_servers.append(server)
        os.startfile(server.start())
        self.status.set('시각 편집기를 열었습니다. 변경 내용은 자동 저장됩니다.')

    def apply_visual_values(self, update):
        self.preview.host.drain_messages()
        form_path, values, saved_form, saved_tex = update
        if not self.form_file or self.form_file.resolve() != form_path:
            return
        if fingerprint(self.form_file) != saved_form or fingerprint(self.form_file.with_suffix('.tex')) != saved_tex:
            return
        # The browser also saves on view changes. Acknowledge the verified
        # files without discarding native edits or the assistant's session.
        if values == self.form_baseline:
            self.form_fingerprint, self.form_tex_fingerprint = saved_form, saved_tex
            return
        if self.values() != self.form_baseline:
            self.status.set('브라우저 저장과 현재 폼 입력이 충돌했습니다. 현재 입력을 보관하고 폼을 다시 여세요.')
            return
        self.preview.reset_document()
        self.form_values = deepcopy(values)
        for key, variable in self.fields.items():
            variable.set(values.get(key, ''))
        for key in ('abstract', 'Progress', 'Problems', 'Plans'):
            self.texts[key].delete('1.0', 'end')
            self.texts[key].insert('1.0', values.get(key, ''))
        self.figures, self.tables = values.get('figures', []), values.get('tables', [])
        self.pending_figures.clear()
        self.form_baseline = deepcopy(self.values())
        self.form_fingerprint = saved_form
        self.form_tex_fingerprint = saved_tex
        self.ai.document_changed(reload=False)
        self.status.set('시각 편집기의 변경 내용을 자동 저장했습니다.')

    def add_figure(self):
        if self.source:
            raise ValueError('원본 편집 모드에서는 LaTeX의 ReportFigure 명령을 사용하세요.')
        # An image needs a durable report-relative destination immediately.
        # Establish the .wr.json location before opening the image picker.
        if not self.form_file and not self.save_report():
            return
        name = filedialog.askopenfilename(filetypes=[('그림', '*.png *.jpg *.jpeg *.pdf')])
        if name:
            self.figure_dialog(name=name)

    def figure_dialog(self, *, name=None, index=None):
        item = self.figures[index] if index is not None else {}
        group = item.get('pair_group')
        original_position = item.get('position', 'after_plans')
        window = tk.Toplevel(self.root)
        window.title('그림 추가' if name else '그림 설정')
        window.transient(self.root)
        window.grab_set()
        form = ttk.Frame(window, padding=(18, 12))
        form.pack(fill='both', expand=True)
        caption = self.entry(form, '그림 설명', item.get('caption', ''))
        ttk.Label(form, text='삽입 위치', style='Field.TLabel').pack(anchor='w', pady=(10, 4))
        labels = {'Abstract와 Progress 사이': 'after_abstract', 'Progress와 Problems 사이': 'after_progress',
                  'Problems와 Plans 사이': 'after_problems', 'Plans 뒤': 'after_plans'}
        position = tk.StringVar(value=next((k for k, v in labels.items() if v == original_position), 'Plans 뒤'))
        ttk.Combobox(form, textvariable=position, values=list(labels), state='readonly', width=34).pack(fill='x')
        if group:
            ttk.Label(form, text='나란히 놓인 두 그림은 함께 이동하며 높이는 35 mm입니다.',
                      style='Hint.TLabel').pack(anchor='w', pady=(10, 0))
        else:
            height = self.entry(form, '그림 높이 (15~120 mm)', str(item.get('height_mm', 45)))

        def apply():
            changes = {'caption': caption.get(), 'position': labels[position.get()]}
            if not group:
                mm = height.get().strip()
                if not mm.isdecimal() or not 15 <= int(mm) <= 120:
                    raise ValueError('그림 높이는 15~120 사이의 정수로 입력하세요.')
                changes['height_mm'] = int(mm)
            if name:
                identity = uuid.uuid4().hex
                relative = 'figures/' + identity + Path(name).suffix.lower()
                self.pending_figures[relative] = Path(name)
                self.figures.append({'file': relative, 'id': identity, **changes})
                # Persist the original image as soon as it is added.
                window.destroy()
                self.preview.refresh()
                self.save_report()
                self.status.set('그림 원본을 저장하고 추가했습니다: ' + position.get())
            else:
                if index >= len(self.figures) or self.figures[index] is not item:
                    raise ValueError('첨부 목록이 변경됐습니다. 그림을 다시 선택하세요.')
                if group and changes['position'] != original_position:
                    occupied = ((f.get('position', 'after_plans'), f.get('pair_group')) for f in self.figures)
                    new_group = preview_data.pair_group_for_position(group, changes['position'], occupied)
                    for other in self.figures:
                        if other.get('pair_group') == group and other.get('position', 'after_plans') == original_position:
                            other.update(position=changes['position'], pair_group=new_group)
                item.update(changes)
                self.preview.refresh(delay=0)
                self.status.set('그림 설정을 적용했습니다. 저장하면 보고서에 반영됩니다.')
                window.destroy()
        buttons = ttk.Frame(form)
        buttons.pack(anchor='e', pady=(16, 2))
        ttk.Button(buttons, text='취소', command=window.destroy).pack(side='left')
        self.button(buttons, '추가' if name else '적용', apply, primary=True)

    def add_table(self):
        if self.source:
            raise ValueError('원본 편집 모드에서는 LaTeX의 ReportTable 명령을 사용하세요.')
        text = simpledialog.askstring('표', 'CSV 행을 입력하세요 (행 구분은 ;). 예: 항목,점수;기준,71.4;개선,73.7')
        if not text:
            return
        rows = list(csv.reader(io.StringIO(text.replace(';', '\n'))))
        if not rows or any(len(r) != len(rows[0]) for r in rows):
            raise ValueError('각 행의 열 수가 같아야 합니다.')
        caption = simpledialog.askstring('표', '표 설명:')
        if caption is not None:
            self.tables.append({'rows': rows, 'caption': caption})
            self.preview.refresh()

    def manage_attachments(self):
        if self.source:
            raise ValueError('원본 편집 모드에서는 LaTeX에서 첨부를 수정하세요.')
        window = tk.Toplevel(self.root)
        window.title('첨부 목록')
        window.transient(self.root)
        window.grab_set()
        listing = tk.Listbox(window, width=70, relief='flat', highlightthickness=1,
                             highlightbackground=via.LINE, highlightcolor=via.ACCENT, foreground=via.INK)
        listing.pack(fill='both', expand=True, padx=18, pady=14)
        def refresh():
            listing.delete(0, 'end')
            for item in self.figures:
                positions = {'after_abstract': 'Abstract 뒤', 'after_progress': 'Progress 뒤',
                             'after_problems': 'Problems 뒤', 'after_plans': 'Plans 뒤'}
                listing.insert('end', '그림: ' + item['caption'] + ' · ' + positions.get(item.get('position', 'after_plans'), 'Plans 뒤'))
            for item in self.tables:
                listing.insert('end', '표: ' + item['caption'])
        def remove():
            if listing.curselection():
                index = listing.curselection()[0]
                if index < len(self.figures):
                    item = self.figures.pop(index)
                    self.pending_figures.pop(item['file'], None)
                    if item.get('pair_group'):
                        for other in self.figures:
                            if (other.get('pair_group') == item['pair_group']
                                    and other.get('position', 'after_plans') == item.get('position', 'after_plans')):
                                other.pop('pair_group', None)
                                other.pop('pair_order', None)
                else:
                    self.tables.pop(index-len(self.figures))
                refresh()
                self.preview.refresh()
        def edit():
            if listing.curselection() and listing.curselection()[0] < len(self.figures):
                index = listing.curselection()[0]
                window.destroy()
                self.figure_dialog(index=index)
        buttons = ttk.Frame(window)
        buttons.pack(anchor='e', padx=18, pady=(0, 14))
        self.button(buttons, '그림 설정', edit)
        ttk.Button(buttons, text='선택 삭제', style='Danger.TButton', command=remove).pack(side='left', padx=(8, 0))
        refresh()

    def build_report(self):
        source = self.save_report()
        if not source:
            return
        if self.date.get() == self.default_date:
            # Follow today in a window left open, unless the author chose another date.
            self.default_date = dt.date.today().isoformat()
            self.date.set(self.default_date)
        date, serial, here = self.date.get(), self.serial.get() or None, self.here.get()
        core.metadata(date)
        def done(result):
            self.status.set(f'PDF 저장 완료 · #{result["serial"]} · {result["week-label"]} · {result["pages"]}페이지 · {result["pdf"]}')
            if not here and not result['record_error'] and self.serial.get() == (serial or ''):
                # The number is recorded now; left in the field, it would also apply to the next report.
                self.serial.set('')
            for message in filter(None, (result['serial_hint'], result['record_error'])):
                messagebox.showwarning('일련번호 확인', message)
            if result['pages'] > 2:
                messagebox.showwarning('분량 검토', f'{result["pages"]}페이지입니다. 2페이지 제한과 불가피한 예외 사유를 검토하세요.')
            os.startfile(result['pdf'])
        self.task(lambda: core.build_report(source, self.config.copy(), date, serial, here), done)

    def preference(self, **values):
        # Small preferences save immediately, leaving the editable paths alone
        # until the user explicitly clicks Save settings.
        self.config.update(values)
        try:
            core.save_config(self.config)
        except (OSError, ValueError):
            self.status.set('변경 사항을 적용했지만 설정 파일에 저장하지 못했습니다.')

    def change_theme(self):
        dark = self.dark_mode.get()
        if self.theme.dark == dark:
            return
        self.theme.set_dark(dark)
        self.theme.fit_rail(self.tabs)
        self.panes.configure(bg=via.BG)
        for text in self.texts.values():
            text.configure(**via.text_colors())
        self.ai.update_theme()
        self.preview.set_dark(dark)
        self.status.set(('다크' if dark else '라이트') + ' 모드를 적용했습니다.')
        self.preference(dark_mode=dark)

    def build_settings(self):
        paths = via.card(self.settings_tab)
        paths.pack(fill='x')
        heading = ttk.Frame(paths)
        heading.pack(fill='x')
        ttk.Label(heading, text='저장 위치 및 LaTeX', style='Title.TLabel').pack(side='left')
        theme = ttk.Frame(heading)
        theme.pack(side='right')
        ttk.Label(theme, text='화면 테마', style='Field.TLabel').pack(side='left', padx=8)
        for label, value in [('라이트', False), ('다크', True)]:
            ttk.Radiobutton(theme, text=label, style='Mode.TRadiobutton', value=int(value),
                            variable=self.dark_mode, command=self.change_theme).pack(side='left', padx=2)
        self.settings = {}
        for key, label in [('pdf_output', '개인 PDF 출력'), ('tex_bin', 'LaTeX bin 폴더')]:
            self.settings[key] = self.entry(paths, label, self.config.get(key, ''),
                                            choose=lambda k=key: self.choose_directory(k))
        ttk.Label(paths, text='Windows용 TeX Live의 bin/windows 폴더를 지정하세요.',
                  style='Hint.TLabel').pack(anchor='w', pady=(6, 0))

        formatting = via.card(self.settings_tab)
        formatting.pack(fill='x', pady=via.GAP)
        ttk.Label(formatting, text='보고서 서식', style='Heading.TLabel').pack(anchor='w')
        self.allow_user_styles = tk.BooleanVar(value=bool(self.config.get('allow_user_styles', False)))
        ttk.Checkbutton(
            formatting,
            text='사용자 Markdown 스타일 허용 (잠금 해제)',
            variable=self.allow_user_styles,
        ).pack(anchor='w', pady=(10, 4))
        ttk.Label(
            formatting, style='Hint.TLabel',
            text='기본값은 보고서 템플릿 서식입니다. 허용하면 <style>의 여백, 글자 크기, 표 스타일을 적용합니다.',
        ).pack(anchor='w')
        tools = via.card(self.settings_tab)
        tools.pack(fill='x')
        ttk.Label(tools, text='실행 환경', style='Heading.TLabel').pack(anchor='w')
        bar = ttk.Frame(tools)
        bar.pack(fill='x', pady=12)
        self.button(bar, '실행 환경 검사', lambda: self.task(
            lambda: core.preflight(self.config),
            lambda r: messagebox.showinfo('실행 환경', json.dumps(r, ensure_ascii=False, indent=2)),
        ), gap=0)
        self.button(bar, 'LaTeX 도구 준비', self.install_tex)
        self.button(bar, 'AI 스킬 등록', self.install_skills)
        ttk.Label(tools, style='Note.TLabel',
                  text='기존 Docker 설정은 변경하지 않습니다.\n로컬 TeX 실행은 shell escape를 차단하지만 Docker와 같은 격리 환경은 아닙니다.').pack(fill='x')

    def install_tex(self):
        if not messagebox.askyesno('LaTeX 도구 준비', 'TinyTeX와 보고서에 필요한 패키지를 다운로드합니다. 인터넷과 충분한 디스크 공간이 필요합니다. 진행할까요?'):
            return
        directory = core.STATE_ROOT / '.runtime'
        def work():
            result = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                                     str(core.ROOT / 'windows/install-tex.ps1'), '-InstallRoot', str(directory)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=3600)
            if result.returncode:
                raise ValueError(result.stdout.decode('utf-8', errors='replace')[-10000:])
            return str(directory / 'TinyTeX/bin/windows')
        def done(path):
            self.settings['tex_bin'].set(path)
            self.save_settings()
            self.status.set('LaTeX 도구가 준비되었습니다.')
        self.task(work, done)

    def install_skills(self):
        from .skills import SERVICES, install
        window = tk.Toplevel(self.root)
        window.title('AI 스킬 등록')
        services = {name: tk.BooleanVar(value=name == 'agents') for name in SERVICES}
        for name, variable in services.items():
            ttk.Checkbutton(window, text=name, variable=variable).pack(anchor='w', padx=20, pady=5)
        replace = tk.BooleanVar()
        ttk.Checkbutton(window, text='충돌한 파일/링크는 백업 후 교체 (디렉터리 제외)', variable=replace).pack(anchor='w', padx=20)
        def register():
            result = install([name for name, value in services.items() if value.get()], replace=replace.get())
            messagebox.showinfo('등록 완료', json.dumps(result, ensure_ascii=False, indent=2))
            window.destroy()
        ttk.Button(window, text='등록', style='Primary.TButton', command=lambda: self.guarded(register)).pack(pady=15)

    def choose_directory(self, key):
        value = filedialog.askdirectory()
        if value:
            self.settings[key].set(value)

    def save_settings(self):
        config = self.config.copy()
        config.update({k: v.get().strip() for k, v in self.settings.items()})
        config['allow_user_styles'] = self.allow_user_styles.get()
        core.save_config(config)
        self.config = core.validate_config(config)
        self.status.set('설정을 저장했습니다.')


def run():
    root = tk.Tk()
    App(root)
    root.mainloop()
