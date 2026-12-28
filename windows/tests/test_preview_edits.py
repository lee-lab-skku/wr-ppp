"""Native text undo and figure selection from the embedded A4 editor."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'windows'), str(ROOT)]


@unittest.skipUnless(os.name == 'nt', 'Windows native writer')
class PreviewEditTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from wr.gui import App

        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=folder, WR_CONFIG=str(Path(folder) / 'config.json')))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.app = App(root)
        self.preview = self.app.preview
        self.text = self.app.texts['Progress']

    def edit(self, before, value):
        self.preview._receive({'type': 'edit', 'document': self.preview.document,
                               'field': 'progress', 'before': before, 'value': value})

    def test_input_replaces_only_changed_text_and_supports_undo(self):
        prefix = '측정 결과 📊\n' * 100
        suffix = '다음 단계 🧪\n' * 100
        self.text.insert('1.0', prefix + suffix)
        self.text.edit_reset()
        changes = []
        replace = self.text.replace

        def record(start, end, value):
            changes.append((self.text.get(start, end), value))
            replace(start, end, value)

        previous = ''
        with patch.object(self.text, 'replace', record):
            for value in ('ㄱ', '가', '각', '각\n😀', '각'):
                self.edit(prefix + previous + suffix, prefix + value + suffix)
                self.assertEqual(self.text.get('1.0', 'end-1c'), prefix + value + suffix)
                self.text.edit_separator()
                previous = value
        self.assertEqual(changes, [('', 'ㄱ'), ('ㄱ', '가'), ('가', '각'), ('', '\n😀'), ('\n😀', '')])
        self.text.edit_undo()
        self.assertEqual(self.text.get('1.0', 'end-1c'), prefix + '각\n😀' + suffix)
        self.text.edit_redo()
        self.assertEqual(self.text.get('1.0', 'end-1c'), prefix + '각' + suffix)

    def test_stale_input_does_not_replace_newer_native_text(self):
        self.text.insert('1.0', '작성란에서 변경')
        self.edit('이전 내용', '늦게 도착한 수정')
        self.assertEqual(self.text.get('1.0', 'end-1c'), '작성란에서 변경')

    def test_same_image_path_does_not_authorize_a_stale_figure_click(self):
        path = 'figures/a.png'
        self.app.figures = [{'id': 'a', 'file': path, 'caption': '첫 번째'},
                            {'id': 'b', 'file': path, 'caption': '두 번째'}]
        self.preview.rendered_figures[1] = deepcopy(self.app.figures)
        click = {'type': 'figure', 'document': self.preview.document, 'revision': 1, 'index': 0, 'path': path}
        with patch.object(self.app, 'figure_dialog') as dialog:
            self.app.figures.reverse()
            self.preview._receive(click)
            self.preview.rendered_figures[2] = deepcopy(self.app.figures)
            self.preview._receive(click)
            self.preview._receive({**click, 'revision': 3})
            self.preview._receive({**click, 'revision': 2, 'path': 'figures/b.png'})
            self.preview.rendered_figures[3] = deepcopy(self.app.figures)
            self.preview.rendered_figures[3][0]['id'] = 'other'
            self.preview._receive({**click, 'revision': 3})
            dialog.assert_not_called()
            self.preview._receive({**click, 'revision': 2})
            dialog.assert_called_once_with(index=0)


if __name__ == '__main__':
    unittest.main()
