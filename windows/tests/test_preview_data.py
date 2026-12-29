"""Native A4 previews use unsaved input and preserve original figure data."""
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'windows'))

from wr import preview_data
from wr.preview_data import layout_figures, preview_state, tex_preview_state


class PreviewDataTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.form = self.root / '작성 중.wr.json'
        self.figures = self.root / 'figures'
        self.figures.mkdir()

    def test_form_is_not_saved_or_mutated(self):
        self.form.write_bytes(b'original')
        values = {
            'title': '새 초안', 'author': '이름', 'project': '팀', 'abstract': '새 요약',
            'Progress': '단락 1\n\n단락 2', 'Problems': '입력 중 $', 'Plans': '분석',
            'private': 'not needed to render',
            'tables': [{'caption': '결과', 'rows': [['조건', '값'], ['A | B', 42]]}],
        }
        before = deepcopy(values)
        with patch.object(preview_data.core, 'compile_tex', side_effect=AssertionError):
            state = preview_state(values, '2027-01-01', ' 7 ', self.form)
        self.assertEqual(self.form.read_bytes(), b'original')
        self.assertFalse(self.form.with_suffix('.tex').exists())
        self.assertEqual(before, values)
        self.assertFalse(state['capabilities']['documentReadOnly'])
        self.assertTrue(state['capabilities']['nativeForm'])
        self.assertNotIn('not needed to render', json.dumps(state))
        for key in ('title', 'author', 'project', 'abstract'):
            self.assertEqual(state[key], values[key])
        self.assertEqual(state['serial'], '7')
        self.assertEqual(state['weekStart'], '2026-12-28')
        self.assertEqual([(e['boxId'], e['text']) for e in state['flow'][:-1]],
                         [('progress', '단락 1'), ('progress', '단락 2'), ('problems', '입력 중 $'), ('plans', '분석')])
        self.assertEqual(state['flow'][-1], {
            'type': 'table', 'caption': '결과', 'rows': [['조건', '값'], ['A | B', '42']]})

    def test_incomplete_dates_and_blank_sections(self):
        for date in ('', '2026-', '2026-02-29', '9999-12-31'):
            with self.subTest(date=date):
                state = preview_state({}, date, '')
                self.assertEqual(state['weekStart'], '')
                self.assertEqual(state['serial'], '')
                self.assertEqual([e['boxId'] for e in state['flow']], ['progress', 'problems', 'plans'])
                self.assertTrue(all(e['type'] == 'block' and e['text'] == '' for e in state['flow']))

    def test_native_markdown_units(self):
        state = preview_state({
            'abstract': '<style>body{font-size:11pt}</style>\n## 요약\n**측정**',
            'Progress': '# 범위\n## 결과\n두 줄\n문단\n* A\n+ B\n1) C\n2. D\n$$\na+b\n$$\nA|B\n---|---\n1|2',
        }, '2026-12-25', '')
        self.assertEqual(state['abstract'], '## 요약\n\n**측정**')
        self.assertEqual([e['text'] for e in state['flow'] if e['boxId'] == 'progress'], [
            '# 범위', '## 결과', '두 줄\n문단', '- A\n- B', '1. C\n2. D', '$$a+b$$', '|A|B|\n|---|---|\n|1|2|'])

    def test_paired_figures_preserve_order_and_placements(self):
        values = {'figures': [
            {'file': 'figures/b.png', 'pair_group': 'p', 'pair_order': 1, 'position': 'after_progress'},
            {'file': 'figures/a.png', 'pair_group': 'p', 'pair_order': 0, 'position': 'after_progress'},
            {'file': 'figures/missing.pdf', 'position': 'after_abstract', 'height_mm': 62},
        ]}
        state = preview_state(values, '', '', self.form)
        self.assertEqual([e['type'] for e in state['flow']], ['figure', 'block', 'figure', 'block', 'block'])
        self.assertEqual(state['flow'][0]['heightMm'], 62)
        self.assertEqual([i['path'] for i in state['flow'][2]['items']], ['figures/a.png', 'figures/b.png'])
        values['figures'].pop(0)
        state = preview_state(values, '', '', self.form)
        self.assertEqual(len(state['flow'][2]['items']), 1)

    def test_move_pair_resize_and_split_preserve_native_fields(self):
        figures = [
            {'file': 'figures/a.png', 'id': 'first', 'caption': '앞', 'height_mm': 60, 'extra': {'x': 1}},
            {'file': 'figures/b.png', 'id': 'second', 'caption': '뒤', 'height_mm': 29},
            {'file': 'figures/c.pdf', 'id': 'third', 'caption': '표지'},
        ]
        before = deepcopy(figures)
        rows = [
            {'position': 'after_abstract', 'indices': [2], 'heightMm': 15, 'file': 'outside.jpg'},
            {'position': 'after_problems', 'indices': [1, 0], 'heightMm': 35},
        ]
        placed = layout_figures(figures, rows)
        self.assertEqual(figures, before)
        self.assertEqual(placed[0], {**figures[2], 'position': 'after_abstract', 'height_mm': 15})
        group = placed[1]['pair_group']
        self.assertTrue(group)
        for order, original in enumerate((figures[1], figures[0])):
            self.assertEqual(placed[order + 1], {**original, 'position': 'after_problems',
                                                'pair_group': group, 'pair_order': order})
        tex = preview_data.core.form_source({'figures': placed})
        self.assertIn(r'\ReportFigure{figures/c.pdf}{표지}{fig:third}{15mm}', tex)
        self.assertIn(r'\ReportFigurePair{figures/b.png}{뒤}{fig:second}{figures/a.png}{앞}{fig:first}', tex)
        self.assertLess(tex.index(r'\ReportFigure{'), tex.index(r'\begin{pppbox}{Progress}'))
        self.assertLess(tex.index(r'\ReportFigurePair{'), tex.index(r'\begin{pppbox}{Plans}'))
        self.assertLess(tex.index(r'\begin{pppbox}{Problems}'), tex.index(r'\ReportFigurePair{'))
        moved = layout_figures(placed, [
            {'position': 'after_progress', 'indices': [2, 1], 'heightMm': 35},
            {'position': 'after_plans', 'indices': [0], 'heightMm': 120},
        ])
        self.assertEqual([item.get('pair_group') for item in moved], [group, group, None])
        self.assertEqual([item.get('pair_order') for item in moved], [0, 1, None])
        state = preview_state({'figures': moved}, '', '')
        items = [item for entry in state['flow'] if entry['type'] == 'figure' for item in entry['items']]
        self.assertEqual([(item['index'], item['heightMm']) for item in items], [(0, 60), (1, 29), (2, 120)])
        split = layout_figures(moved, [
            {'position': 'after_progress', 'indices': [i], 'heightMm': items[i]['heightMm']}
            for i in (1, 2, 0)
        ])
        self.assertEqual([item['id'] for item in split], ['second', 'third', 'first'])
        self.assertEqual([item['height_mm'] for item in split], [29, 120, 60])
        self.assertFalse(any('pair_group' in item or 'pair_order' in item for item in split))
        self.assertNotIn(r'\ReportFigurePair', preview_data.core.form_source({'figures': split}))
        split[-1]['extra']['x'] = 7
        self.assertEqual(figures, before)

    def test_layout_does_not_combine_distinct_pairs_with_reused_names(self):
        figures = [{'pair_group': 'old', 'position': position, 'pair_order': order}
                   for position in ('after_abstract', 'after_plans') for order in (0, 1)]
        rows = [{'position': 'after_progress', 'indices': pair, 'heightMm': 35}
                for pair in ([0, 1], [2, 3])]
        placed = layout_figures(figures, rows)
        self.assertEqual(placed[0]['pair_group'], 'old')
        self.assertNotEqual(placed[0]['pair_group'], placed[2]['pair_group'])
        self.assertEqual(placed[2]['pair_group'], placed[3]['pair_group'])
        for row, indices in zip(rows, ([0, 2], [1, 3])):
            row['indices'] = indices
        regrouped = layout_figures(figures, rows)
        self.assertTrue(all(item['pair_group'] != 'old' for item in regrouped))
        self.assertNotEqual(regrouped[0]['pair_group'], regrouped[2]['pair_group'])

    def test_layout_rejects_unknown_missing_duplicate_and_invalid_members(self):
        figures = [{'file': 'figures/a.jpg'}, {'file': 'figures/b.jpg'}]
        before = deepcopy(figures)
        valid = {'position': 'after_plans', 'indices': [0, 1], 'heightMm': 35}
        bad = [None, {}, [], [None], [{}], [valid, valid], [{**valid, 'indices': [0]}]]
        for key, values in {
            'position': [None, 'progress', 'after_unknown', []],
            'indices': [None, [], [0, 1, 2], [-1, 1], [0, 2], [0, 0], [False, 1], [0.0, 1], ['0', 1], [[], 1]],
            'heightMm': [None, 14, 121, 30.5, True, '45'],
        }.items():
            bad.extend([[{**valid, key: value}] for value in values])
        for layout in bad:
            with self.subTest(layout=layout), self.assertRaises(ValueError):
                layout_figures(figures, layout)
        self.assertEqual(figures, before)
        self.assertEqual(layout_figures([], []), [])
        unchanged = [{**valid, 'indices': [index], 'heightMm': 45} for index in (0, 1)]
        self.assertEqual(layout_figures(figures, unchanged), before)

    def previews(self, *files, pending=None):
        values = {'figures': [{'file': name} for name in files]}
        state = preview_state(values, '', '', self.form, pending)
        return [item['prev'] for e in state['flow'] if e['type'] == 'figure' for item in e['items']]

    def test_image_cache_tracks_replacements_and_pending_files(self):
        path = self.figures / 'sample.png'
        data = base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8A'
            'AQUBAScY42YAAAAASUVORK5CYII=')
        path.write_bytes(data)
        expected = 'data:image/png;base64,' + base64.b64encode(data).decode()
        self.assertEqual(self.previews('figures/sample.png'), [expected])
        with patch.object(Path, 'open', side_effect=AssertionError('text-only refresh reread the image')):
            self.assertEqual(self.previews('figures/sample.png'), [expected])
        path.write_bytes(b'not a raster')
        self.assertEqual(self.previews('figures/sample.png'), [''])
        picked = self.root / '사진.png'
        picked.write_bytes(data)
        self.assertEqual(self.previews('figures/sample.png', pending={'figures/sample.png': picked}), [expected])

    def test_paths_and_image_size_budget(self):
        data = b'\xff\xd8\xffJPEG'
        (self.root / 'outside.jpg').write_bytes(data)
        (self.figures / 'a.jpg').write_bytes(data)
        (self.figures / 'b.jpeg').write_bytes(data)
        with patch.object(preview_data, '_IMAGE_BUDGET', len(data)):
            previews = self.previews('../outside.jpg', 'figures/../outside.jpg', str(self.root / 'outside.jpg'),
                                     'https://example.org/a.jpg', 'figures/a.pdf', 'figures/a.jpg', 'figures/b.jpeg')
        self.assertEqual(previews[:5], [''] * 5)
        self.assertTrue(previews[5].startswith('data:image/jpeg;base64,'))
        self.assertEqual(previews[6], '')

    def test_linked_image_is_never_read(self):
        outside = self.root / 'outside.jpg'
        outside.write_bytes(b'\xff\xd8\xffJPEG')
        try:
            os.link(outside, self.figures / 'image.jpg')
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertEqual(self.previews('figures/image.jpg'), [''])

    def test_tex_uses_buffer_without_reading_source_or_expanding_inputs(self):
        source = self.root / 'main.tex'
        text = r"""
        \documentclass{article}
        \begin{document}
        % hidden metadata
        \ReportHeader{Unsaved}{Author}{Project}
        \begin{reportabstract}Abstract\end{reportabstract}
        \begin{pppbox}{Progress}
        \ReportSubsection{Heading}
        \[ x + y \]

        \input{separate-file}
        \end{pppbox}
        \ReportFigure{../outside.png}{Caption}{fig:unsafe}{45mm}
        \begin{pppbox}{Plans}\end{pppbox}
        \end{document}
        """
        with patch.object(Path, 'open', side_effect=AssertionError('unexpected file access')):
            state = tex_preview_state(text, '2026-12-25', '42', source)
        self.assertFalse(source.exists())
        self.assertEqual(state['title'], 'Unsaved')
        self.assertEqual(state['weekStart'], '2026-12-21')
        self.assertEqual(state['serial'], '42')
        self.assertTrue(state['capabilities']['documentReadOnly'])
        self.assertFalse(state['capabilities']['nativeForm'])
        self.assertNotIn('hidden metadata', json.dumps(state))
        self.assertEqual(state['flow'][0]['heading'], 'Heading')
        self.assertEqual(state['flow'][1]['text'], '$$x + y$$')
        self.assertEqual(state['flow'][2]['type'], 'opaque')
        self.assertEqual(state['flow'][3]['items'][0]['prev'], '')
        self.assertEqual(state['flow'][4], {'type': 'block', 'boxId': 'plans', 'text': ''})

    def test_tex_template_and_missing_structures(self):
        template = (ROOT / 'template.tex').read_text(encoding='utf-8')
        state = tex_preview_state(template, '', '', self.root / 'main.tex')
        self.assertTrue(state['title'])
        self.assertEqual({e.get('boxId') for e in state['flow'] if e.get('boxId')},
                         {'progress', 'problems', 'plans'})
        for text in ('', r'\begin{document}abc\end{document}',
                     r'\begin{document}\ReportHeader{a}{b}{c}\end{document}',
                     r'\begin{document}\begin{pppbox}{Progress}A\end{pppbox}\end{document}',
                     template.replace(r'\end{document}', '')):
            with self.assertRaisesRegex(ValueError, 'PDF 생성'):
                tex_preview_state(text, '', '', self.root / 'main.tex')


if __name__ == '__main__':
    unittest.main()
