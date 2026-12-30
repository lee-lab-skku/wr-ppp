import datetime as dt
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wr import core, skills, visual_editor
from pypdf import PdfWriter


def pdf(pages=1, width=595, height=842):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width, height)
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.storage = self.root / '보고서 원본'
        self.storage.mkdir()
        self.config = {'pdf_output': str(self.root / 'output')}
        self.source = self.storage / '보고서.pdf'
        self.source.write_bytes(pdf())

    def compile(self, *args, **kwargs):
        return pdf()

    def test_week_month_boundary(self):
        self.assertEqual(core.metadata('2026-08-31'), {'report-date': '2026-08-31', 'week-label': '2026-09-W1',
                                                     'week-start': '2026-08-31', 'week-end': '2026-09-06'})
        self.assertEqual(core.metadata('2027-01-01')['week-label'], '2026-12-W5')

    def test_latex_error_summary_hides_package_noise(self):
        log = 'package line\n' * 200 + './wr-input.tex:8: LaTeX Error: broken.\nhelp\nl.8 bad\nNo pages'
        summary = core.latex_error_summary(log)
        self.assertIn('LaTeX Error: broken', summary)
        self.assertNotIn('package line', summary)

    def test_week_all_days_share_label(self):
        for day in range(365):
            date = dt.date(2026, 1, 1) + dt.timedelta(days=day)
            meta = core.metadata(date.isoformat())
            self.assertEqual(meta['week-label'], core.metadata(meta['week-start'])['week-label'])
            self.assertEqual(meta['week-label'], core.metadata(meta['week-end'])['week-label'])

    def test_invalid_dates(self):
        for date in ('2026-02-29', '2026-1-01', '2026-13-01', 'hello'):
            with self.subTest(date=date), self.assertRaises(ValueError):
                core.metadata(date)

    def test_form_escapes_special_characters(self):
        source = core.form_source({'title': 'A & B_2 50%', 'Progress': r'\input{secret}'})
        self.assertIn(r'A \& B\_2 50\%', source)
        self.assertIn(r'\textbackslash{}input\{secret\}', source)
        self.assertIn(r'\usepackage{kotex}', source)

    def test_form_preserves_inline_and_display_math(self):
        source = core.form_source({'Progress': r'결과는 $a_1 + b^2$이며 $$E=mc^2$$ 입니다.'})
        self.assertIn(r'결과는 $a_1 + b^2$이며 $$E=mc^2$$ 입니다.', source)

    def test_form_rejects_unclosed_or_unsafe_math(self):
        for value in ('$a', r'$\input{secret}$', '$$'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                core.form_source({'Progress': value})

    def test_markdown_block_and_inline_conversion(self):
        converted = core.markdown_to_latex(
            '## 실험 결과\n\n**굵게**, *기울임*, `sample_id` 및 [문서](https://example.com/a_b?q=1&x=2)\n\n'
            '- 첫 항목\n- 수식 $a_1+b^2$\n\n1. 확인\n2) 기록'
        )
        self.assertIn(r'\bfseries 실험 결과', converted)
        self.assertIn(r'\textbf{굵게}', converted)
        self.assertIn(r'\emph{기울임}', converted)
        self.assertIn(r'\texttt{sample\_id}', converted)
        self.assertIn(r'\href{https://example.com/a\_b?q=1\&x=2}{문서}', converted)
        self.assertIn(r'\begin{itemize}', converted)
        self.assertIn(r'\begin{enumerate}', converted)
        self.assertIn(r'\item 수식 $a_1+b^2$', converted)

    def test_markdown_display_math_and_hard_break(self):
        converted = core.markdown_to_latex('첫 줄  \n둘째 줄 $$E=mc^2$$\n\n$$\na_1 + b_2\n$$')
        self.assertIn('첫 줄' + r'\\', converted)
        self.assertIn(r'둘째 줄 $$E=mc^2$$', converted)
        self.assertIn('\\[\na_1 + b_2\n\\]', converted)

    def test_markdown_escapes_raw_latex_and_rejects_invalid_input(self):
        self.assertIn(r'\textbackslash{}input\{secret\}', core.markdown_to_latex(r'\input{secret}'))
        self.assertEqual(core.markdown_to_latex(r'가격은 10\$입니다'), r'가격은 10\$입니다')
        for value in ('$a', '[파일](file:///secret)', r'$\input{secret}$'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                core.markdown_to_latex(value)

    def test_word_style_formatting_and_heading_levels(self):
        converted = core.markdown_to_latex(
            '## 큰 소제목\n### 하위 제목\n#### 세부 제목\n'
            '[font=sans][size=12]**강조**[/size][/font] ++밑줄++ ~~취소선~~'
        )
        self.assertIn(r'\bfseries 큰 소제목', converted)
        self.assertIn(r'\itshape 하위 제목', converted)
        self.assertIn(r'\itshape 세부 제목', converted)
        self.assertIn(r'\textsf{{\fontsize{12pt}{14.4pt}\selectfont \textbf{강조}}}', converted)
        self.assertIn(r'\underline{밑줄}', converted)
        self.assertIn(r'\sout{취소선}', converted)

    def test_embedded_css_controls_latex_layout(self):
        css = '''<style>
        @page { size: A4; margin: 9mm 10mm 8mm 10mm; }
        body { font-size: 8.7pt; line-height: 1.18; }
        h2 { font-size: 11.3pt; line-height: 1.06; margin: 5px 0 2px 0; }
        p { margin: 1px 0 2px 0; }
        table { width: 100%; font-size: 7.9pt; margin: 2px 0 3px 0; }
        th, td { padding: 1.5px 3px; border: 1px solid #aaa; }
        </style>'''
        source = core.form_source({'Progress': css + '\n## 결과\n본문'}, allow_styles=True)
        self.assertNotIn('<style>', source)
        self.assertIn(r'\geometry{top=9mm,right=10mm,bottom=8mm,left=10mm,includefoot,footskip=4mm}', source)
        self.assertIn(r'\fontsize{8.7pt}{10.266pt}\selectfont', source)
        self.assertIn(r'\fontsize{11.3pt}{11.978pt}', source)
        self.assertIn(r'\vspace{3.75pt}', source)

    def test_user_css_is_locked_by_default_and_can_be_unlocked(self):
        value = '<style>@page { margin: 1mm; } body { font-size: 16pt; }</style>\n# 1.1 제목'
        locked = core.form_source({'Progress': value})
        unlocked = core.form_source({'Progress': value}, allow_styles=True)
        self.assertNotIn(r'\geometry{top=1mm', locked)
        self.assertNotIn(r'\fontsize{16pt}', locked)
        self.assertIn(r'\geometry{top=1mm', unlocked)
        self.assertIn(r'\fontsize{16pt}', unlocked)
        self.assertIn(r'\ReportHeading{1.1 제목}', locked)

    def test_markdown_headings_do_not_add_numbers(self):
        converted = core.markdown_to_latex('# 1.1 큰 제목\n## 1.1.1 작은 제목')
        self.assertIn(r'\ReportHeading{1.1 큰 제목}', converted)
        self.assertIn(r'\bfseries 1.1.1 작은 제목', converted)
        self.assertNotIn(r'\thereportsubsection', converted)

    def test_markdown_pipe_table_conversion(self):
        converted = core.markdown_to_latex(
            '| 항목 | 값 |\n|---|---:|\n| 평균 | 3.2 ms |\n| 최대 | **9.1 ms** |'
        )
        self.assertIn(r'\begin{tabularx}{\linewidth}{|X|X|}', converted)
        self.assertIn(r'\textbf{항목} & \textbf{값}', converted)
        self.assertIn(r'평균 & 3.2 ms', converted)
        self.assertIn(r'최대 & \textbf{9.1 ms}', converted)

    def test_markdown_image_reference_becomes_attachment_note(self):
        converted = core.markdown_to_latex('![전체 형상](/mnt/data/Image6.jpg)')
        self.assertIn(r'\textit{[그림 추가 필요: 전체 형상]}', converted)

    def test_form_table_rows(self):
        source = core.form_source({'tables': [{'caption': '표', 'rows': [['A', 'B'], ['1', '2']]}]})
        self.assertIn('A & B \\\\\n1 & 2', source)

    def test_form_rejects_unsafe_figure(self):
        with self.assertRaises(ValueError):
            core.form_source({'figures': [{'file': '../secret.pdf', 'id': 'x', 'caption': ''}]})

    def test_figures_are_inserted_at_selected_boundaries(self):
        figures = [
            {'file': f'figures/{position}.png', 'id': position, 'caption': position, 'position': position}
            for position in ('after_abstract', 'after_progress', 'after_problems', 'after_plans')
        ]
        source = core.form_source({'figures': figures})
        locations = {position: source.index('{fig:' + position + '}') for position in
                     ('after_abstract', 'after_progress', 'after_problems', 'after_plans')}
        progress = source.index(r'\begin{pppbox}{Progress}')
        problems = source.index(r'\begin{pppbox}{Problems}')
        plans = source.index(r'\begin{pppbox}{Plans}')
        self.assertLess(source.index(r'\end{reportabstract}'), locations['after_abstract'])
        self.assertLess(locations['after_abstract'], progress)
        self.assertLess(source.index(r'\end{pppbox}', progress), locations['after_progress'])
        self.assertLess(locations['after_progress'], problems)
        self.assertLess(source.index(r'\end{pppbox}', problems), locations['after_problems'])
        self.assertLess(locations['after_problems'], plans)
        self.assertGreater(locations['after_plans'], source.index(r'\end{pppbox}', plans))

    def test_legacy_figure_defaults_after_plans(self):
        source = core.form_source({'figures': [{'file': 'figures/legacy.png', 'id': 'legacy', 'caption': ''}]})
        self.assertGreater(source.index('{fig:legacy}'), source.index(r'\end{pppbox}', source.index(r'\begin{pppbox}{Plans}')))

    def test_visual_editor_state_round_trip(self):
        values = {'title': '제목', 'author': '작성자', 'project': '과제', 'abstract': '요약',
                  'Progress': '진행', 'Problems': '문제', 'Plans': '계획',
                  'tables': [{'caption': '보존', 'rows': [['A']]}],
                  'figures': [{'file': 'figures/a.png', 'id': 'a', 'caption': '그림',
                               'position': 'after_progress', 'height_mm': 62}]}
        state = visual_editor.values_to_state(values, '2026-09-14')
        restored = visual_editor.state_to_values(state, values)
        for key in ('title', 'author', 'project', 'abstract', 'Progress', 'Problems', 'Plans', 'tables'):
            self.assertEqual(restored[key], values[key])
        self.assertEqual(restored['figures'][0]['height_mm'], 62)
        self.assertEqual(restored['figures'][0]['position'], 'after_progress')

    def test_visual_figure_height_and_pair_render(self):
        figures = [
            {'file': 'figures/a.png', 'id': 'a', 'caption': 'A', 'position': 'after_plans',
             'pair_group': 'g', 'pair_order': 0},
            {'file': 'figures/b.jpg', 'id': 'b', 'caption': 'B', 'position': 'after_plans',
             'pair_group': 'g', 'pair_order': 1},
            {'file': 'figures/c.pdf', 'id': 'c', 'caption': 'C', 'position': 'after_plans',
             'height_mm': 73},
        ]
        source = core.form_source({'figures': figures})
        self.assertIn(r'\ReportFigurePair{figures/a.png}{A}{fig:a}{figures/b.jpg}{B}{fig:b}', source)
        self.assertIn(r'\ReportFigure{figures/c.pdf}{C}{fig:c}{73mm}', source)

    def test_invalid_figure_position_is_rejected(self):
        with self.assertRaises(ValueError):
            core.form_source({'figures': [{'file': 'figures/x.png', 'id': 'x', 'caption': '', 'position': 'inside'}]})

    def test_inspect_actual_pdf(self):
        import hashlib
        info = core.inspect_pdf(self.source)
        self.assertEqual(info['pages'], 1)
        self.assertEqual(info['sha256'], hashlib.sha256(self.source.read_bytes()).hexdigest())

    def test_encrypted_pdf_rejected(self):
        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        writer.encrypt('secret')
        writer.write(self.source)
        with self.assertRaises(ValueError):
            core.inspect_pdf(self.source)

    def test_failed_report_preserves_both_outputs(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        destination = Path(self.config['pdf_output']) / (self.storage.name + '.pdf')
        destination.parent.mkdir()
        destination.write_bytes(b'old-final')
        local = self.storage / destination.name
        local.write_bytes(b'old-local')
        with patch.object(core, 'compile_tex', side_effect=ValueError('build failed')):
            with self.assertRaises(ValueError):
                core.build_report(tex, self.config, serial=1)
        self.assertEqual(destination.read_bytes(), b'old-final')
        self.assertEqual(local.read_bytes(), b'old-local')

    def test_locked_destination_has_actionable_error_and_preserves_file(self):
        destination = self.root / 'locked.pdf'
        destination.write_bytes(b'old')
        real_replace = os.replace
        def locked(source, target):
            if Path(target) == destination:
                raise PermissionError(5, 'Access denied')
            return real_replace(source, target)
        with patch.object(os, 'replace', side_effect=locked):
            with self.assertRaisesRegex(ValueError, 'PDF 뷰어를 닫고'):
                core.atomic_write(destination, b'new')
        self.assertEqual(destination.read_bytes(), b'old')

    def test_serial_is_recorded_per_week_and_kept_on_rebuild(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        record = Path(self.config['pdf_output']) / core.SERIAL_RECORD
        with patch.object(core, 'compile_tex', self.compile):
            with self.assertRaisesRegex(ValueError, '첫 보고서라면 1'):
                core.build_report(tex, self.config, date='2026-12-24')
            for date, serial, expected in (('2026-12-24', '14', '14'), ('2026-12-21', None, 14),
                                           ('2026-12-31', None, 15), ('2026-12-24', None, 14)):
                with self.subTest(date=date, serial=serial):
                    result = core.build_report(tex, self.config, date=date, serial=serial)
                    self.assertEqual((result['serial'], result['record_error']), (expected, ''))
            with self.assertRaisesRegex(ValueError, '(?s)2027년에 맞는지.*이어 가면 16'):
                core.build_report(tex, self.config, date='2027-01-04')
            # The unrecorded week precedes others, so its place in the sequence is unknown.
            with self.assertRaisesRegex(ValueError, '앞선 주'):
                core.build_report(tex, self.config, date='2026-12-17')
        name = self.storage.name
        self.assertEqual(record.read_text(encoding='utf-8').splitlines()[1:],
                         [f'2026-12-W4\t14\t{name}', f'2026-12-W5\t15\t{name}'])

    def test_here_uses_the_record_without_changing_it(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        record = Path(self.config['pdf_output']) / core.SERIAL_RECORD
        record.parent.mkdir()
        record.write_text(f'2026-12-W4\t14\t{self.storage.name}\n', encoding='utf-8')
        before = record.read_bytes()
        with patch.object(core, 'compile_tex', self.compile):
            result = core.build_report(tex, self.config, date='2026-12-31', here=True)
            self.assertEqual(result['serial'], 15)
            self.assertIn('2026-12-W4의 #14', result['serial_hint'])
            core.build_report(tex, self.config, date='2026-12-31', serial=3, here=True)
        self.assertEqual(Path(result['pdf']).parent, self.storage)
        self.assertEqual(record.read_bytes(), before)

    def test_record_failure_keeps_the_pdf_and_is_reported(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        with patch.object(core, 'compile_tex', self.compile), \
                patch.object(core, 'record_serial', side_effect=OSError('denied')):
            result = core.build_report(tex, self.config, serial=5)
        self.assertTrue(Path(result['pdf']).is_file())
        self.assertIn('#5을(를) 기록하지 못했습니다', result['record_error'])

    def test_number_is_recorded_even_if_the_local_copy_cannot_be_removed(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        local = self.storage / (self.storage.name + '.pdf')
        local.write_bytes(b'open in a viewer')
        unlink = Path.unlink
        def held(path, *args, **kwargs):
            if path == local:
                raise PermissionError(13, 'in use')
            return unlink(path, *args, **kwargs)
        with patch.object(core, 'compile_tex', self.compile), patch.object(Path, 'unlink', held), \
                self.assertRaises(PermissionError):
            core.build_report(tex, self.config, serial=5, date='2026-12-31')
        self.assertEqual(core.read_serials(Path(self.config['pdf_output']) / core.SERIAL_RECORD)['2026-12-W5'][0], 5)

    def test_replaced_and_shared_numbers_are_pointed_out(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        record = Path(self.config['pdf_output']) / core.SERIAL_RECORD
        record.parent.mkdir()
        record.write_text('2026-12-W5\t15\tWR15\n', encoding='utf-8')
        with patch.object(core, 'compile_tex', self.compile):
            shared = core.build_report(tex, self.config, date='2026-12-31')
            replaced = core.build_report(tex, self.config, date='2026-12-31', serial='1')
        self.assertIn('WR15의 #15로 기록되어', shared['serial_hint'])
        self.assertIn('#15로 기록되어 있던 번호를 #1', replaced['serial_hint'])

    def test_locked_record_does_not_suggest_another_output_folder(self):
        record = self.root / core.SERIAL_RECORD
        with patch.object(os, 'replace', side_effect=PermissionError(5, 'Access denied')), \
                self.assertRaisesRegex(ValueError, '열어 둔 프로그램') as caught:
            core.record_serial(record, '2026-12-W5', 'WR15', 15)
        self.assertNotIn('PDF', str(caught.exception).replace(str(record), ''))
        self.assertEqual([path for path in self.root.iterdir() if path.is_file()], [])

    def test_unreadable_record_stops_before_compilation(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        record = Path(self.config['pdf_output']) / core.SERIAL_RECORD
        record.parent.mkdir()
        record.write_text('2026-12-W4 14 WR14\n', encoding='utf-8')
        with patch.object(core, 'compile_tex', side_effect=AssertionError('compiled')):
            for serial in (None, 3):
                with self.subTest(serial=serial), self.assertRaisesRegex(ValueError, '1번째 줄'):
                    core.build_report(tex, self.config, serial=serial)

    def test_report_no_input_mutation(self):
        tex = self.storage / 'custom name.tex'
        tex.write_text('% retained comment\nhello', encoding='utf-8')
        before = tex.read_bytes()
        with patch.object(core, 'compile_tex', self.compile):
            core.build_report(tex, self.config, serial=17, date='2026-09-04')
        self.assertEqual(before, tex.read_bytes())

    def test_report_stages_only_source_and_referenced_assets(self):
        tex = self.storage / 'main.tex'
        tex.write_text(r'\includegraphics{figures/chart.png}', encoding='utf-8')
        figure = self.storage / 'figures' / 'chart.png'
        figure.parent.mkdir()
        figure.write_bytes(b'image')
        unrelated = self.storage / 'large-unrelated.bin'
        unrelated.write_bytes(b'x' * 1024)
        observed = {}

        def compile_report(directory, source, config, definitions=''):
            observed['files'] = sorted(str(path.relative_to(directory)).replace('\\', '/')
                                       for path in Path(directory).rglob('*') if path.is_file())
            return pdf()

        with patch.object(core, 'compile_tex', compile_report):
            core.build_report(tex, self.config, serial=1)
        self.assertEqual(observed['files'], ['figures/chart.png', 'wr-input.tex'])

    def test_report_stages_report_figure_and_pair_assets(self):
        tex = self.storage / 'report.wr.tex'
        tex.write_text(
            r'\ReportFigure{figures/one.png}{Caption with \textbf{nested}}{fig:one}{45mm}' + '\n' +
            r'\ReportFigurePair{figures/two.jpg}{Two}{fig:two}{figures/three.pdf}{Three}{fig:three}',
            encoding='utf-8',
        )
        figures = self.storage / 'figures'
        figures.mkdir()
        for name in ('one.png', 'two.jpg', 'three.pdf'):
            (figures / name).write_bytes(name.encode())
        observed = {}

        def compile_report(directory, source, config, definitions=''):
            observed['files'] = sorted(str(path.relative_to(directory)).replace('\\', '/')
                                       for path in Path(directory).rglob('*') if path.is_file())
            return pdf()

        with patch.object(core, 'compile_tex', compile_report):
            core.build_report(tex, self.config, serial=1)
        self.assertEqual(observed['files'], [
            'figures/one.png', 'figures/three.pdf', 'figures/two.jpg', 'wr-input.tex'])

    def test_report_preserves_missing_figure_commands_for_placeholders(self):
        tex = self.storage / 'report.wr.tex'
        source = (
            r'\ReportFigure{figures/missing.png}{Missing}{fig:missing}{45mm}' + '\n' +
            r'\ReportFigurePair{figures/present.png}{Present}{fig:present}'
            r'{figures/absent.pdf}{Absent}{fig:absent}')
        tex.write_text(source, encoding='utf-8')
        figures = self.storage / 'figures'
        figures.mkdir()
        (figures / 'present.png').write_bytes(b'image')
        observed = {}

        def compile_report(directory, entry, config, definitions=''):
            observed['source'] = (Path(directory) / entry).read_text(encoding='utf-8')
            observed['files'] = sorted(str(path.relative_to(directory)).replace('\\', '/')
                                       for path in Path(directory).rglob('*') if path.is_file())
            return pdf()

        with patch.object(core, 'compile_tex', compile_report):
            core.build_report(tex, self.config, serial=1)
        self.assertEqual(observed['source'], source)
        self.assertEqual(observed['files'], ['figures/present.png', 'wr-input.tex'])
        self.assertEqual(tex.read_text(encoding='utf-8'), source)

    def test_skill_alias_destinations_are_deduplicated(self):
        with patch.object(Path, 'symlink_to') as link:
            result = skills.install(['agents', 'codex', 'gemini', 'copilot', 'antigravity'], home=self.root)
        self.assertEqual(link.call_count, 2)
        self.assertEqual(result['installed'], [str(self.root / '.agents/skills/wr-wr'),
                                             str(self.root / '.gemini/config/skills/wr-wr')])

    def test_interactive_skill_registration_selects_only_requested_ai(self):
        import importlib.util
        script = core.ROOT / 'windows/register_skills.py'
        spec = importlib.util.spec_from_file_location('register_skills', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        messages = []
        with patch.object(module, 'install') as register:
            register.return_value = {'installed': ['one'], 'backups': []}
            result = module.main(read=lambda _: '2', write=messages.append, home=self.root)
        self.assertEqual(result, 0)
        register.assert_called_once_with(['claude'], home=self.root)
        self.assertTrue(any('Claude' in message for message in messages))

    @unittest.skipUnless(os.name == 'nt', 'Requires Windows junction semantics')
    def test_skill_uses_windows_junction_when_symlink_is_not_permitted(self):
        source = core.ROOT / 'skills/wr-wr'
        destination = self.root / '.agents/skills/wr-wr'
        destination.parent.mkdir(parents=True)
        with patch.object(Path, 'symlink_to', side_effect=PermissionError('denied')), \
             patch.object(skills.subprocess, 'run') as run, \
             patch.object(skills, '_is_link', return_value=True):
            run.return_value.returncode = 0
            skills._create_link(source, destination)
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ['powershell.exe', '-NoProfile', '-NonInteractive'])
        environment = run.call_args.kwargs['env']
        self.assertEqual(environment['WR_SKILL_LINK'], str(destination))
        self.assertEqual(environment['WR_SKILL_SOURCE'], str(source))

    @unittest.skipUnless(os.name == 'nt', 'Requires Windows link semantics')
    def test_skill_real_windows_links_resolve_to_canonical_sources(self):
        result = skills.install(['agents', 'claude'], home=self.root)
        expected = [self.root / service / 'skills/wr-wr' for service in ('.agents', '.claude')]
        self.assertEqual(result['installed'], [str(path) for path in expected])
        try:
            for path in expected:
                self.assertTrue(skills._is_link(path), path)
                self.assertEqual(path.resolve(), (core.ROOT / 'skills' / path.name).resolve())
                self.assertTrue((path / 'SKILL.md').is_file())
        finally:
            for path in reversed(expected):
                if skills._is_link(path):
                    skills._remove_link(path)

    @unittest.skipUnless(os.name == 'nt', 'Requires Windows junction semantics')
    def test_skill_junction_detection_supports_python_without_isjunction(self):
        source = core.ROOT / 'skills/wr-wr'
        destination = self.root / 'skill-junction'
        with patch.object(Path, 'symlink_to', side_effect=PermissionError('denied')):
            skills._create_link(source, destination)
        try:
            with patch.object(skills.os.path, 'isjunction', None, create=True):
                self.assertTrue(skills._is_link(destination))
        finally:
            skills._remove_link(destination)

    def test_config_preflight_preserves_existing_state(self):
        config_file = self.root / 'config.json'
        config_file.write_text('{"old": true}', encoding='utf-8')
        blocked = self.root / 'blocked'
        blocked.write_text('file', encoding='utf-8')
        with patch.dict(os.environ, WR_CONFIG=str(config_file)), self.assertRaises(ValueError):
            core.save_config(dict(self.config, tex_bin=str(blocked / 'child')))
        self.assertEqual(config_file.read_text(), '{"old": true}')
        self.assertFalse(Path(self.config['pdf_output']).exists())

    def test_setup_can_repair_invalid_saved_path(self):
        from wr.cli import main
        config_file = self.root / 'config.json'
        config_file.write_text('{"pdf_output": "relative"}', encoding='utf-8')
        with patch.dict(os.environ, WR_CONFIG=str(config_file)):
            self.assertEqual(main(['setup', '--pdf-output', self.config['pdf_output']]), 0)
            self.assertEqual(core.read_config()['pdf_output'], self.config['pdf_output'])

    def test_skill_rollback_preserves_concurrent_replacement(self):
        original = self.root / '.agents/skills/wr-wr'
        original.parent.mkdir(parents=True)
        original.write_text('old', encoding='utf-8')
        def create_link(source, destination):
            if destination == original:
                destination.write_text('concurrent user file', encoding='utf-8')
            else:
                raise OSError('second installation failed')
        with patch.object(skills, '_create_link', create_link), self.assertRaisesRegex(ValueError, '백업'):
            skills.install(['agents', 'claude'], replace=True, home=self.root)
        self.assertEqual(original.read_text(), 'concurrent user file')
        self.assertEqual(original.with_name('wr-wr.backup').read_text(), 'old')

    def test_invalid_pdf_preserves_report(self):
        tex = self.storage / 'main.tex'
        tex.write_text('test')
        target = Path(self.config['pdf_output']) / (self.storage.name + '.pdf')
        target.parent.mkdir()
        target.write_bytes(pdf())
        previous = target.read_bytes()
        with patch.object(core, 'compile_tex', return_value=b'not PDF'), self.assertRaises(Exception):
            core.build_report(tex, self.config, serial=1)
        self.assertEqual(target.read_bytes(), previous)

    def test_skill_preflight_preserves_conflicting_files(self):
        existing = self.root / '.claude/skills/wr-wr'
        existing.parent.mkdir(parents=True)
        existing.write_text('existing')
        with self.assertRaises(ValueError):
            skills.install(['agents', 'claude'], home=self.root)
        self.assertFalse((self.root / '.agents').exists())
        self.assertEqual(existing.read_text(), 'existing')

    def test_skill_permission_failure_restores_backup(self):
        existing = self.root / '.agents/skills/wr-wr'
        existing.parent.mkdir(parents=True)
        existing.write_text('existing')
        with patch.object(skills, '_create_link', side_effect=PermissionError('denied')), self.assertRaises(ValueError):
            skills.install(['agents'], replace=True, home=self.root)
        self.assertEqual(existing.read_text(), 'existing')
        self.assertFalse(existing.with_name('wr-wr.backup').exists())

    def test_removed_admin_commands_and_options_are_rejected(self):
        from contextlib import redirect_stderr
        from wr.cli import main
        for args in (['admin-paths'], ['discover'], ['probe-report'], ['build-bundle'], ['open-bundle'],
                     ['notify-issues'], ['notify-held'], ['setup', '--admin-output', 'old'],
                     ['setup', '--admin-data', 'old'], ['install-skills', '--services', 'agents', '--admin']):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), patch.object(core, 'read_config') as read:
                with self.assertRaises(SystemExit) as error:
                    main(args)
                self.assertEqual(error.exception.code, 2)
                read.assert_not_called()

    def test_setup_preserves_unused_legacy_paths_without_validating_them(self):
        from wr.cli import main
        config_file = self.root / 'config.json'
        old = {'admin_output': 'offline', 'admin_data': 'unavailable'}
        config_file.write_text(json.dumps(old), encoding='utf-8')
        with patch.dict(os.environ, WR_CONFIG=str(config_file)):
            self.assertEqual(main(['setup', '--pdf-output', self.config['pdf_output']]), 0)
            self.assertEqual(core.read_config(), {**old, **self.config})


if __name__ == '__main__':
    unittest.main()
