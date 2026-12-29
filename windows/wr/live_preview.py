"""The A4 surface edits the same in-memory report as the native writer."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import tkinter as tk
from tkinter import ttk

from . import preview_data, via
from .webview import WebView


TEXT_FIELDS = ('title', 'author', 'project', 'abstract', 'Progress', 'Problems', 'Plans')


def _render(snapshot, section, follow, document, revision):
    # No Tcl objects or file writes on the worker thread.
    convert, args = snapshot
    state = convert(*args)
    data = {'type': 'render', 'state': state, 'section': section, 'follow': follow,
            'document': document, 'revision': revision}
    if state['capabilities']['nativeForm']:
        # The renderer splits Markdown into blocks and pages. When editing we
        # need the unmodified source, including whitespace and style directives.
        data['fields'] = {key.lower(): args[0][key] for key in TEXT_FIELDS}
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'))


class LivePreview(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, style='Card.TFrame', padding=(12, 10))
        self.app = app
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='report-preview')
        self.future = self.timer = None
        self.ready = self.follow = False
        self.dark = False
        self.document = self.revision = 0
        self.rendered_figures = {}
        self.undo_layouts, self.redo_layouts = [], []
        self.zoom = 100
        self.page_count = 0
        self.page_revision = None
        self.captured_form = None
        heading = ttk.Frame(self)
        heading.pack(fill='x', pady=(0, 8))
        title = ttk.Label(heading, text='A4 미리보기', style='Heading.TLabel')
        title.pack(side='left')
        heading.bind('<Configure>', lambda event: title.configure(
            text='A4' if event.width < 395 else 'A4 미리보기'))
        self.pages = ttk.Label(heading, style='Field.TLabel')
        self.pages.pack(side='left', padx=7)
        self.figures_button = ttk.Button(heading, text='그림 ▾', style='Small.TButton', command=self._figure_menu)
        self.figures_button.pack(side='left')
        self.menu = tk.Menu(self.figures_button, tearoff=False)
        self.menu.add_command(label='그림 추가…', command=lambda: app.guarded(app.add_figure))
        self.menu.add_command(label='첨부 목록…', command=lambda: app.guarded(app.manage_attachments))
        self.menu.add_separator()
        self.menu.add_command(label='배치 실행 취소', command=lambda: self._restore_layout(False))
        self.menu.add_command(label='배치 다시 실행', command=lambda: self._restore_layout(True))
        controls = ttk.Frame(heading)
        controls.pack(side='right')
        self.scale = tk.StringVar(value='맞춤')
        for label, value in [('−', -10), ('+', 10), ('폭 맞춤', 'fit')]:
            ttk.Button(controls, text=label, style='Small.TButton',
                       command=lambda v=value: self.change_zoom(v)).pack(side='left', padx=2)
            if value == -10:
                ttk.Label(controls, textvariable=self.scale, width=6,
                          anchor='center', style='Hint.TLabel').pack(side='left')

        body = ttk.Frame(self, style='Page.TFrame')
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.host = WebView(body, self._receive, self._failed)
        self.host.grid(row=0, column=0, sticky='nsew')
        self.notice = tk.Label(body, bg=via.BG, fg=via.MUTED, text='미리보기 준비 중…',
                               font=app.theme.body, wraplength=280, justify='center')
        self.notice.grid(row=0, column=0, sticky='nsew')
        self.bind('<Map>', lambda event: self.refresh(delay=0))
        self.bind('<Destroy>', self._destroy)

    def set_dark(self, enabled):
        """Change only the surrounding UI. Leave the active A4 editor and zoom intact."""
        self.dark = bool(enabled)
        self.host.configure(bg=via.BG)
        self.notice.configure(bg=via.BG, fg=via.MUTED)
        self.menu.configure(background=via.SURFACE, foreground=via.INK, disabledforeground=via.MUTED,
                            activebackground=via.SOFT, activeforeground=via.ACCENT)
        if self.page_count:
            self._show_pages(self.page_count)
        if self.ready:
            self.host.post(json.dumps({'type': 'theme', 'dark': self.dark}))

    def _show_pages(self, count):
        self.page_count = count
        ok, warn, over = ('#83e5a4', '#ffd482', '#ffa5b4') if self.dark else ('#16833b', '#b26a00', '#b3263e')
        self.pages.configure(text=f'{count}쪽 · 초과' if count > 2 else f'예상 {count}쪽',
                             foreground=over if count > 2 else warn if count == 2 else ok)

    def _clear_pages(self):
        # A resize or font load can still report the previous sheet while
        # the new render is pending, or indefinitely in Write mode.
        self.page_revision = None
        self.captured_form = None
        if self.page_count:
            self.page_count = 0
            self.pages.configure(text='')

    def page_count_for(self, values):
        # Tk may still have a pending <<Modified>> event when a request starts.
        return self.page_count if values == self.captured_form else 0

    def reset_document(self):
        self._cancel()
        self._clear_pages()
        self.document += 1
        self.rendered_figures.clear()
        self.undo_layouts.clear()
        self.redo_layouts.clear()
        if self.ready:
            self.host.post('{"type":"reset"}')

    def _figure_menu(self):
        button = self.figures_button
        self.host.drain_messages()
        for index, history in enumerate((self.undo_layouts, self.redo_layouts), start=3):
            available = history and history[-1][0] == self.app.figures
            self.menu.entryconfigure(index, state='normal' if available else 'disabled')
        try:
            self.menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        finally:
            self.menu.grab_release()

    def _restore_layout(self, redo):
        history, opposite = self.undo_layouts, self.redo_layouts
        if redo:
            history, opposite = opposite, history
        if not self.app.source and history and history[-1][0] == self.app.figures:
            current, previous = history.pop()
            opposite.append((previous, current))
            self.app.figures = deepcopy(previous)
            self.app.status.set('그림 배치를 다시 적용했습니다.' if redo else '그림 배치를 되돌렸습니다.')
        self.refresh(delay=0)

    def _apply_layout(self, message):
        # Accept an older view after a text-only refresh, never after a change
        # to the attachment order, identity, pair membership or properties.
        original = self.rendered_figures.get(message.get('revision'))
        if original != self.app.figures:
            raise ValueError('첨부 목록이 변경됐습니다. 그림 배치를 다시 확인하세요.')
        updated = preview_data.layout_figures(original, message.get('layout'))
        if updated != original:
            self.undo_layouts.append((deepcopy(updated), original))
            del self.undo_layouts[:-30]
            self.redo_layouts.clear()
            self.app.figures = updated
            self.app.status.set('그림 배치를 변경했습니다. 그림 메뉴에서 되돌릴 수 있습니다. 저장하면 파일에 반영됩니다.')
        self.refresh(delay=0)

    def _edit_text(self, message):
        field = message.get('field')
        key = next((k for k in TEXT_FIELDS if k.lower() == field), None)
        value = message.get('value')
        if not key or not isinstance(value, str) or '\x00' in value:
            raise ValueError('편집 내용을 읽을 수 없습니다.')
        variable = self.app.fields.get(key)
        text = self.app.texts.get(key)
        current = variable.get() if variable else text.get('1.0', 'end-1c')
        if current == value:
            return
        if current != message.get('before'):
            raise ValueError('작성란에서 내용이 변경됐습니다. 현재 내용을 확인한 후 다시 편집하세요.')
        if variable:
            variable.set(value)
        else:
            # WebView sends the whole section on each input. Keep unchanged
            # text out of Tk's undo stack, including during IME composition.
            start = 0
            old_end, new_end = len(current), len(value)
            while start < old_end and start < new_end and current[start] == value[start]:
                start += 1
            while old_end > start and new_end > start and current[old_end - 1] == value[new_end - 1]:
                old_end -= 1
                new_end -= 1
            text.replace(f'1.0+{start}c', f'1.0+{old_end}c', value[start:new_end])
            self.refresh()  # An AI request can arrive before Tk dispatches <<Modified>>.
        self.app.status.set('A4 수정 내용을 작성란에 반영했습니다. 저장하면 파일에 반영됩니다.')

    def _destroy(self, event):
        self._cancel()
        self.worker.shutdown(wait=False, cancel_futures=True)

    def _failed(self, reason):
        self.ready = False
        self._cancel()
        self._display_error('WebView2 미리보기를 열 수 없습니다.\n작성과 PDF 생성은 계속 사용할 수 있습니다.\n\n'
                            + reason[:180])

    def _display_error(self, text):
        self.host.grid_remove()
        self.notice.configure(text=text)
        self.notice.grid()
        self._clear_pages()

    def _receive(self, message):
        kind = message.get('type')
        if kind == 'ready':
            self.ready = True
            self.set_dark(self.dark)
            self.refresh(delay=0)
        elif kind == 'pages':
            if (self.page_revision is None or message.get('document') != self.document
                    or message.get('revision') != self.page_revision):
                return
            self.zoom = message['zoom']
            self.scale.set(f'{self.zoom}%')
            self._show_pages(message['count'])
        elif not self.app.source and message.get('document') == self.document:
            try:
                if kind in ('section', 'editing'):
                    self.app.jump_to_section(message.get('section'), focus=kind == 'section')
                elif kind == 'edit':
                    self._edit_text(message)
                elif kind == 'ask':
                    self.app.ask_from_preview(message)
                elif kind == 'layout':
                    self._apply_layout(message)
                elif kind == 'history':
                    self._restore_layout(message.get('redo') is True)
                elif kind == 'figure':
                    index = message.get('index')
                    # Two attachments may use the same image under different IDs.
                    revision = message.get('revision')
                    if (type(revision) is int and self.rendered_figures.get(revision) == self.app.figures
                            and type(index) is int and 0 <= index < len(self.app.figures)
                            and self.app.figures[index].get('file') == message.get('path')):
                        self.app.guarded(lambda: self.app.figure_dialog(index=index))
            except (ValueError, TypeError) as exc:
                self.app.status.set(str(exc))
                self.host.post('{"type":"reset"}')
                self.refresh(delay=0)

    def change_zoom(self, step):
        if self.ready:
            value = 'fit' if step == 'fit' else min(250, max(20, self.zoom + step))
            self.host.post(json.dumps({'type': 'zoom', 'value': value}))

    def _cancel(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if self.future:
            self.future.cancel()
            self.future = None

    def refresh(self, *, delay=300, follow=False):
        # Only the latest snapshot can reach the browser, even after a slow
        # image read or a switch to a different report during conversion.
        self._cancel()
        self._clear_pages()
        self.follow |= follow
        if self.ready and self.winfo_ismapped():
            self.timer = self.after(delay, self._capture)

    def _capture(self):
        self.timer = None
        app = self.app
        self.figures_button.configure(state='disabled' if app.source else 'normal')
        date, serial = app.date.get(), app.serial.get()
        if app.source:
            snapshot = preview_data.tex_preview_state, (
                app.texts['LaTeX'].get('1.0', 'end-1c'), date, serial, app.source)
            section = ''
        else:
            values = app.preview_values()
            snapshot = preview_data.preview_state, (
                values, date, serial, app.form_file, app.pending_figures.copy())
            section = app.current_section()
        self.revision += 1
        self.captured_form = None if app.source else values
        self.future = self.worker.submit(_render, snapshot, section, self.follow, self.document, self.revision)
        self.timer = self.after(20, self._publish)

    def _publish(self):
        if not self.future.done():
            self.timer = self.after(30, self._publish)
            return
        self.timer = None
        try:
            payload = self.future.result()
            self.notice.grid_remove()
            self.host.grid()
            self.rendered_figures[self.revision] = self.captured_form['figures'] if self.captured_form else None
            if len(self.rendered_figures) > 4:
                self.rendered_figures.pop(next(iter(self.rendered_figures)))
            self.host.post(payload)
            self.page_revision = self.revision
            self.follow = False
        except Exception as exc:
            self._display_error(f'미리보기를 갱신할 수 없습니다.\n{str(exc)[:180]}')
        finally:
            self.future = None
