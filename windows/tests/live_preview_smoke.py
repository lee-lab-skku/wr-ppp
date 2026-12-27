"""Opt-in Windows smoke test. Run with .venv/Scripts/python.exe windows/tests/live_preview_smoke.py."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'windows'), str(ROOT)]

from wr import core
from wr.gui import App


def exercise(root, report):
    errors = []
    root.report_callback_exception = lambda kind, error, trace: errors.append(error)
    app = App(root)
    app.form_file = report / '초안.wr.json'
    preview = app.preview

    def until(check, description, timeout=10):
        # Tk's native Windows message loop also delivers the WebView2 callbacks.
        deadline = time.monotonic() + timeout
        while not check():
            if time.monotonic() >= deadline:
                raise AssertionError(f'Timed out waiting for {description}. {preview.notice["text"]}')
            root.after(40, root.quit)
            root.mainloop()
            if errors:
                raise errors[0]

    def javascript(script):
        task = preview.host.web.ExecuteScriptAsync(script)
        until(lambda: task.IsCompleted, 'WebView2 script')
        return json.loads(task.GetAwaiter().GetResult())

    def mode(value):
        next(button for button in app.write_actions.winfo_children()
             if isinstance(button, ttk.Radiobutton) and button['value'] == value).invoke()
        until(lambda: (app.writer.winfo_ismapped(), preview.winfo_ismapped()) ==
              (value != 'preview', value != 'write'), f'{value} mode')

    # Set the theme before the browser starts, then switch with a live editor.
    app.dark_mode.set(True)
    app.change_theme()
    until(lambda: preview.ready and preview.page_count == 1, 'initial A4 page', timeout=30)
    assert javascript('getComputedStyle(document.body).backgroundColor') == 'rgb(16, 21, 34)'
    assert javascript('getComputedStyle(document.querySelector(".page")).backgroundColor') == 'rgb(255, 255, 255)'
    assert app.view_mode.get() == 'split' and app.writer.winfo_ismapped()
    assert not javascript('!!document.querySelector("#pages [contenteditable=true], #pages textarea")')

    # Render the actual account controls, including disabled button tiles.
    # Never inspect the user's credential store or launch a real login.
    with patch('wr.ai_vault.read', return_value=None), patch('wr.ai_vault.exists', return_value=False):
        app.tabs.select(app.settings_tab)
        until(lambda: app.settings_actions.winfo_ismapped(), 'settings actions')
        app.ai.provider.set('ChatGPT')
        next(b for b in app.settings_actions.winfo_children() if b['text'] == 'AI 계정 관리').invoke()
        accounts = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel)
                        and w.title() == 'AI 계정 관리')
        accounts.attributes('-alpha', 0)
        until(lambda: accounts.apply.winfo_ismapped(), 'account dialog')
        assert accounts.apply.instate(['disabled']) and not accounts.stop
        accounts.close()
        app.tabs.select(app.write_tab)
        until(lambda: preview.winfo_ismapped(), 'return to A4')

    app.fields['title'].set('한글 & 실험')
    app.serial.set('413')
    app.editor_tabs.select(1)
    body = app.texts['Progress']
    body.insert('1.0', '중간 결과')
    until(lambda: javascript('document.querySelector("#pages [data-section=progress].current")'
                             '?.innerText.includes("중간 결과")'), 'unsaved Korean text')
    rendered = javascript('document.getElementById("pages").innerText')
    assert '한글 & 실험' in rendered and '#413' in rendered
    body.tag_add('sel', '1.0', 'end-1c')
    next(button for button in app.format_bar.winfo_children() if button['text'] == '굵게').invoke()
    assert body.get('1.0', 'end-1c') == '**중간 결과**'
    until(lambda: javascript('document.querySelector("#pages [data-section=progress] b")'
                             '?.textContent === "중간 결과"'), 'bold toolbar formatting')

    javascript('document.querySelector("#pages .rpt-title").click()')
    javascript("""var field = document.querySelector('.a4-editor textarea');
        field.value = 'A4에서 쓴 한글 제목';
        field.dispatchEvent(new Event('input'));
        document.querySelector('.a4-editor .done').click();""")
    until(lambda: app.fields['title'].get() == 'A4에서 쓴 한글 제목', 'title edit')
    javascript('document.querySelector("#pages [data-section=problems] .box-body-slice").click()')
    javascript("""var field = document.querySelector('.a4-editor textarea');
        field.value = '문제 **없음**';
        field.dispatchEvent(new Event('input'));""")
    until(lambda: app.texts['Problems'].get('1.0', 'end-1c') == '문제 **없음**' and
          app.current_section() == 'problems', 'A4 to native text sync')
    until(lambda: javascript('document.querySelector("#pages [data-section=problems] b")'
                             '?.textContent === "없음"'), 'live A4 update during edit')
    app.dark_mode.set(False)
    app.change_theme()
    until(lambda: javascript('document.documentElement.dataset.theme') == 'light', 'A4 light mode')
    assert javascript('document.querySelector(".a4-editor textarea").value') == '문제 **없음**'
    javascript('document.querySelector(".a4-editor .cancel").click()')
    until(lambda: app.texts['Problems'].get('1.0', 'end-1c') == '', 'cancel A4 edit')

    # Select text in the actual A4 Markdown editor and send it to a fake
    # provider. Approval must be the only step that changes either pane.
    app.ai.provider.set('Codex')
    javascript("""document.querySelector("#pages [data-section=progress] .box-body-slice").click();
        var field = document.querySelector('.a4-editor textarea');
        field.setSelectionRange(2,7);
        field.dispatchEvent(new KeyboardEvent('keydown', {key:'k',ctrlKey:true,bubbles:true}));""")
    until(lambda: app.ai.winfo_ismapped() and app.ai.scope.get() == '선택 영역', 'Ctrl+K from A4')
    app.ai.composer.insert('1.0', '간결하게')
    with patch('wr.ai_codex.detect', return_value=True), patch('wr.ai_codex.run', return_value=
            '제안입니다.\n<<<WR_CHANGES>>>\n{"changes":{"selection":"측정 결과"}}') as run:
        app.ai.send_button.invoke()
        until(lambda: app.ai.pending, 'AI proposal')
        assert json.loads(run.call_args.args[0].split('\n')[-1])['fields'] == {'selection': '중간 결과'}
    assert body.get('1.0', 'end-1c') == '**중간 결과**'
    app.ai.accept.invoke()
    until(lambda: javascript('document.querySelector("#pages [data-section=progress] b")'
                             '?.textContent === "측정 결과"'), 'approved edit on A4')
    app.ai.undo_button.invoke()
    app.toggle_ai(False)
    until(lambda: not app.ai.winfo_ismapped() and javascript(
          'document.querySelector("#pages [data-section=progress] b")?.textContent === "중간 결과"'),
          'undo and restore split view')
    until(lambda: int(preview.scale.get()[:-1]) == round(javascript(
          'parseFloat(document.querySelector("#pages").style.transform.slice(6))*100')), 'updated scale')

    width = 'document.querySelector("#pages .page").getBoundingClientRect().width'
    original_width, fit = javascript(width), preview.zoom
    preview.change_zoom(10)
    until(lambda: preview.zoom == fit + 10, 'zoom in')
    assert javascript(width) > original_width
    preview.change_zoom('fit')
    until(lambda: preview.zoom == fit, 'fit width')

    app.panes.sash_place(0, app.writer.winfo_width() + 30, 0)
    root.update_idletasks()
    writer_width = app.writer.winfo_width()
    mode('write')
    app.texts['Plans'].insert('1.0', '추가 측정')
    mode('preview')
    until(lambda: javascript('document.querySelector("#pages [data-section=plans]")'
                             '?.innerText.includes("추가 측정")'), 'edit made in write mode')
    javascript('document.querySelector("#pages [data-section=plans]").click()')
    until(lambda: app.view_mode.get() == 'split' and app.current_section() == 'plans'
          and app.writer.winfo_ismapped(), 'section jump to native editor')
    assert abs(app.writer.winfo_width() - writer_width) <= 1

    app.figures.append({'id': 'sample', 'file': 'figures/sample.png', 'caption': '측정 결과'})
    app.pending_figures['figures/sample.png'] = ROOT / 'windows/wr/icons/report.png'
    app.preview.refresh(delay=0)
    until(lambda: javascript('document.querySelector("#pages .fig-img")?.naturalWidth > 0'),
          'local image preview')
    javascript('document.querySelector("#pages .fig-img").click()')
    until(lambda: root.grab_current() is not None, 'figure properties')
    form, = root.grab_current().winfo_children()
    position = next(child for child in form.winfo_children() if isinstance(child, ttk.Combobox))
    position.current(1)
    height = [child for row in form.winfo_children() for child in row.winfo_children()
              if isinstance(child, ttk.Entry)][-1]
    height.delete(0, 'end')
    height.insert(0, '60')
    next(child for row in form.winfo_children() for child in row.winfo_children()
         if isinstance(child, ttk.Button) and child['text'] == '적용').invoke()
    assert app.figures[0]['height_mm'] == 60 and app.figures[0]['position'] == 'after_progress'
    until(lambda: javascript('document.querySelector("#pages .fig-one").offsetHeight === Math.round(60*840/174)'
                             ' && !!(document.querySelector("#pages .fig-one").compareDocumentPosition('
                             'document.querySelector("#pages [data-section=problems]")) & Node.DOCUMENT_POSITION_FOLLOWING)'),
          'updated image size and position')

    app.figures.append({'id': 'second', 'file': 'figures/second.png', 'caption': '두 번째 그림'})
    app.pending_figures['figures/second.png'] = ROOT / 'windows/wr/icons/pencil-accent.png'
    app.preview.refresh(delay=0)
    until(lambda: javascript('document.querySelectorAll("#pages .fig-one").length === 2'), 'two figures')
    javascript("""
      const sheet = document.getElementById('pages');
      window.dragFigure = (source, target) => {
        const center = node => {
          const r = node.getBoundingClientRect();
          return {clientX:r.left+r.width/2,clientY:r.top+r.height/2};
        };
        const from = center(source), to = center(target);
        for (const type of ['pointerdown','pointermove','pointerup']){
          source.dispatchEvent(new PointerEvent(type,{bubbles:true,cancelable:true,
            pointerType:'mouse',pointerId:1,button:0,buttons:type === 'pointerup'?0:1,
            ...(type==='pointerdown'?from:to)}));
        }
      };
      dragFigure(sheet.querySelectorAll('.drag-handle')[1], sheet.querySelector('.merge-left'));
    """)
    until(lambda: app.figures[0].get('pair_group') and javascript(
          'document.querySelectorAll("#pages .fig-block").length === 1'), 'drag to pair')
    assert [item['id'] for item in app.figures] == ['second', 'sample']
    assert app.figures[0]['pair_group'] == app.figures[1]['pair_group']
    assert all(item['position'] == 'after_progress' for item in app.figures)
    assert 'ReportFigurePair' in core.form_source(app.values())
    javascript('dragFigure(document.querySelector("#pages .drag-handle"),'
               'document.querySelector(\'#pages .gap[data-gap-scope="outside"][data-gap-idx="0"]\'))')
    until(lambda: app.figures[0].get('position') == 'after_abstract' and javascript(
          'document.querySelectorAll("#pages .fig-block").length === 2'), 'split by dragging')
    assert not any('pair_group' in item for item in app.figures)
    assert app.figures[1]['height_mm'] == 60
    for key, count in [('z', 1), ('y', 2)]:
        javascript(f'document.dispatchEvent(new KeyboardEvent("keydown", {{key:"{key}",ctrlKey:true}}))')
        until(lambda: javascript('document.querySelectorAll("#pages .fig-block").length') == count, 'layout history')
    assert not list(report.iterdir()), 'A4 preview changes unexpectedly wrote files'
    app.form_file = report.parent / 'saved' / '결과.wr.json'
    tex = app.save_report()
    saved = json.loads(app.form_file.read_text(encoding='utf-8'))
    assert saved['title'] == 'A4에서 쓴 한글 제목' and saved['figures'] == app.figures
    output = tex.read_text(encoding='utf-8')
    assert output.index('figures/second.png') < output.index('{Progress}') < output.index('figures/sample.png')

    app.texts['Plans'].insert('end', ''.join(f'\n\n반복 측정 {n}' for n in range(1, 151)))
    until(lambda: preview.page_count > 2, 'page limit warning')
    assert '초과' in preview.pages['text']
    assert javascript('document.querySelectorAll("#pages .page").length') == preview.page_count
    assert '반복 측정 150' in javascript('document.getElementById("pages").innerText')

    app.source = report / 'test.tex'
    app.editor_tabs.select(4)
    source = app.texts['LaTeX']
    source.insert('1.0', 'unsupported document')
    until(lambda: preview.notice.winfo_ismapped() and 'PDF' in preview.notice['text'], 'source format hint')
    source.delete('1.0', 'end')
    source.insert('1.0', core.form_source({'title': '복구한 미리보기'}))
    until(lambda: preview.page_count == 1 and javascript(
          'document.querySelector("#pages .rpt-title").textContent === "복구한 미리보기"'), 'valid source recovery')


@contextmanager
def workspace():
    folder = tempfile.TemporaryDirectory()
    try:
        yield Path(folder.name)
    finally:
        # WebView2 closes its profile files asynchronously after Tk is destroyed.
        deadline = time.monotonic() + 8
        while True:
            try:
                folder.cleanup()
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)


def main():
    with workspace() as temp:
        report = temp / 'report'
        report.mkdir()
        with patch.dict(os.environ, WR_CONFIG=str(temp / 'config.json')), \
             patch('wr.ai_codex.list_models', return_value=[('sample', 'Sample')]), \
             patch.object(core, 'STATE_ROOT', temp), \
             patch.object(core, 'build_report', side_effect=AssertionError) as build, \
             patch.object(core, 'compile_tex', side_effect=AssertionError) as compile_tex:
            root = tk.Tk()
            root.attributes('-alpha', 0)
            try:
                exercise(root, report)
            finally:
                root.destroy()
            build.assert_not_called()
            compile_tex.assert_not_called()
            assert not list(report.iterdir()), 'Preview saved files to the report folder'
    print('Tk + WebView2 live preview smoke test passed')


if __name__ == '__main__':
    main()
