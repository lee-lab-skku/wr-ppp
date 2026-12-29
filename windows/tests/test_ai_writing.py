"""Local prompt scope, streaming and proposal validation. No provider required."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'windows'), str(ROOT)]

from wr.ai_writing import MARKER, Reply, build_prompt, parse_reply, visible_text


def suggestion(data):
    return '변경점을 정리했습니다.\n' + MARKER + '\n' + json.dumps(data, ensure_ascii=False)


class WritingTests(unittest.TestCase):
    def setUp(self):
        self.fields = dict(title='실험', author='연구원', project='검토', abstract='내용',
                           Progress='진행', Problems='문제', Plans='계획')
        self.figures = [
            {'id': 'private-id', 'file': 'figures/private.png', 'caption': '온도',
             'pair_group': 'private-group', 'pair_order': 1, 'height_mm': 26},
            {'file': 'figures/another.png', 'caption': '속도', 'pair_group': 'private-group',
             'pair_order': 0, 'prev': 'private-bytes'},
        ]
        self.tables = [
            {'caption': '측정값', 'rows': [['표본', '값'], ['A', 42]], 'extra': {'keep': 'private-data'}},
            {'rows': [['추가 정보']]},
        ]
        self.attachments = {'figures': self.figures, 'tables': self.tables}

    def test_prompt_only_sends_requested_data(self):
        history = [('앞선 질문', suggestion({'changes': {'Plans': '이전 제안 원문'}}))]
        prompt = build_prompt('다듬어 줘', self.fields, history, reference='참고 원문', rules='짧은 문장',
                              **self.attachments)
        self.assertNotIn('private', prompt)
        self.assertNotIn('figures/', prompt)
        self.assertNotIn('이전 제안 원문', prompt)
        data = json.loads(prompt.split('\n')[-1])
        self.assertEqual(data['history'], [{'question': '앞선 질문', 'answer': '변경점을 정리했습니다.'}])
        self.assertEqual(data['fields'], self.fields)
        self.assertEqual(data['rules'], '짧은 문장')
        self.assertEqual(data['reference'], '참고 원문')
        self.assertEqual(data['figures'][0], {'index': 0, 'caption': '온도', 'position': 'after_plans',
                                              'heightMm': 26, 'pair': 0, 'order': 1, 'displayNumber': 2})
        self.assertEqual(data['figures'][1]['pair'], 0)
        self.assertEqual(data['tables'][0]['rows'][1], ['A', '42'])

    def test_display_numbers_follow_positions_and_pair_order_but_captions_target_original_indices(self):
        self.figures.insert(1, {'caption': '다른 그림'})
        self.figures.append({'caption': '첫 번째', 'position': 'after_progress'})
        prompt = build_prompt('그림 1과 그림 2 설명을 바꿔 줘', self.fields, [], **self.attachments)
        data = json.loads(prompt.split('\n')[-1])
        self.assertEqual([f['displayNumber'] for f in data['figures']], [3, 4, 2, 1])
        before = deepcopy(self.figures)
        layout = [{'position': 'after_abstract', 'indices': [3], 'heightMm': 15},
                  {'position': 'after_progress', 'indices': [1], 'heightMm': 45},
                  {'position': 'after_plans', 'indices': [2, 0], 'heightMm': 35}]
        captions = [{'index': 3, 'caption': '그림 하나'}, {'index': 2, 'caption': '그림 둘'},
                    {'index': 0, 'caption': '온도'}]
        reply = parse_reply(suggestion({'captions': captions, 'layout': layout}), self.fields, **self.attachments)
        self.assertEqual(list(reply.captions.items()), [(2, '그림 둘'), (3, '그림 하나')])
        self.assertEqual(reply.layout, layout)
        self.assertEqual(before, self.figures)

    def test_caption_changes_are_unique_and_restricted_to_known_figures(self):
        valid = {'index': 0, 'caption': '온도'}
        for bad in (None, {}, [valid, valid], [{}], [{**valid, 'file': 'new.jpg'}],
                    [{**valid, 'caption': None}], [{**valid, 'index': 2}], [{**valid, 'index': -1}],
                    [{**valid, 'index': False}], [{**valid, 'caption': '$열린 수식'}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_reply(suggestion({'captions': bad}), self.fields, **self.attachments)
        raw = suggestion({'captions': [valid]})
        with self.assertRaises(ValueError):
            parse_reply(raw, {'selection': '그림'}, **self.attachments)
        with self.assertRaises(ValueError):
            parse_reply(raw, self.fields)

    def test_narrow_scope_omits_attachment_data(self):
        for fields in ({'selection': 'a\nb'}, {'Progress': '진행'}, {'LaTeX': '원본'}, {}):
            with self.subTest(fields=fields):
                prompt = build_prompt('문장 확인', fields, [], **self.attachments)
                data = json.loads(prompt.split('\n')[-1])
                self.assertEqual(data['fields'], fields)
                self.assertNotIn('tables', data)
                self.assertNotIn('figures', data)
                self.assertNotIn('추가 정보', prompt)
                self.assertNotIn('온도', prompt)
        for fields in ({'unknown': 'secret'}, {'selection': 'a', 'title': 'b'}, {'LaTeX': 'a', 'Plans': 'b'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                build_prompt('문장 확인', fields, [])

    def test_stream_hides_partial_marker_and_json(self):
        raw = suggestion({'changes': {'Plans': '숨겨진 구조'}})
        for i in range(raw.index(MARKER) + 1, len(raw) + 1):
            self.assertEqual(visible_text(raw[:i]), '변경점을 정리했습니다.')
        self.assertEqual(visible_text('x < 3'), 'x < 3')
        self.assertEqual(visible_text('<<<문장>>>'), '<<<문장>>>')
        self.assertEqual(visible_text(MARKER), '')

    def test_plain_question_and_read_only_source(self):
        plain = '일반 답변\n{"changes":{"Plans":"예시"}}'
        self.assertEqual(parse_reply(plain, self.fields), Reply(plain))
        for fields in ({'LaTeX': '원문'}, {}):
            self.assertNotIn(MARKER, build_prompt('질문', fields, []))
            self.assertEqual(parse_reply('설명', fields), Reply('설명'))
            with self.assertRaises(ValueError):
                parse_reply(suggestion({'changes': {'LaTeX': '주입'}}), fields)

    def test_selected_text_exact_whitespace_and_field_replacements(self):
        selection = {'selection': '첫 줄\n두 번째 줄'}
        change = {'selection': '  First line\n다음 줄  '}
        self.assertEqual(parse_reply(suggestion({'changes': change}), selection).changes, change)
        updated = {'Progress': '## 요약\n- **확인** $s^2$'}
        raw = suggestion({'changes': {**updated, 'title': self.fields['title']}})
        self.assertEqual(parse_reply(raw, self.fields), Reply('변경점을 정리했습니다.', updated))
        fenced = raw.replace(MARKER, MARKER + '\n```json') + '\n```'
        self.assertEqual(parse_reply(fenced, self.fields).changes, updated)
        with self.assertRaises(ValueError):
            parse_reply(raw, selection)
        with self.assertRaises(ValueError):
            parse_reply(suggestion({'changes': {'Progress': '오류 $수식'}}), self.fields)

    def test_rejects_malformed_duplicate_or_unrelated_commands(self):
        bad = ['{} trailing', '[1]', '{"changes": null}', '{"changes":{"Plans":42}}',
               '{"changes":{"Plans":"\\u0000"}}', '{"changes":{"Plans":"\\ud800"}}',
               '{"changes":{"Plans":"X","Plans":"Y"}}', '{"changes":{},"changes":{}}',
               '{"changes":{"Plans":"가능","private":"누락"}}', '{"command":"실행"}', '{']
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_reply('제안\n' + MARKER + '\n' + raw, self.fields)
        with self.assertRaises(ValueError):
            parse_reply('  ', self.fields)

    def test_attachments_keep_identity_and_non_text_data(self):
        original = deepcopy(self.attachments)
        layout = [{'indices': [1], 'position': 'after_abstract', 'heightMm': 45},
                  {'indices': [0], 'position': 'after_plans', 'heightMm': 26}]
        tables = [{'index': 1}, {'index': 0, 'caption': '결과', 'rows': [['시편', '값'], ['A', '42']]}]
        raw = suggestion({'layout': layout, 'tables': tables})
        reply = parse_reply(raw, self.fields, **self.attachments)
        self.assertEqual(reply.layout, layout)
        self.assertEqual(reply.tables, [self.tables[1], {'caption': '결과', 'rows': [['시편', '값'], ['A', 42]],
                                                        'extra': {'keep': 'private-data'}}])
        reply.tables[1]['extra']['keep'] = ''
        self.assertEqual(original, self.attachments)
        unchanged = {'tables': [{'index': 0}, {'index': 1}]}
        self.assertIsNone(parse_reply(suggestion(unchanged), self.fields, **self.attachments).tables)
        for key, value in [('tables', tables), ('layout', layout)]:
            raw = suggestion({key: value})
            with self.assertRaises(ValueError):
                parse_reply(raw, {'Plans': '글'}, **self.attachments)
            with self.assertRaises(ValueError):
                parse_reply(raw, self.fields)

    def test_invalid_layout_or_table_invalidates_entire_proposal(self):
        valid = {'position': 'after_progress', 'indices': [0, 1], 'heightMm': 35}
        for row in ({**valid, 'heightMm': 5}, {**valid, 'indices': [0]}, {**valid, 'indices': [1, 1]},
                    {**valid, 'file': 'another.png'}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                parse_reply(suggestion({'changes': {'Plans': '수정'}, 'layout': [row]}), self.fields,
                            **self.attachments)
        for proposal in ([], [{'index': 0}], [{'index': 0}, {'index': 0}], [{'index': 1}, {'index': 2}],
                         [{'index': 0}, {'index': 1, 'file': '새 파일'}], [{'index': False}, {'index': 1}],
                         [{'index': 0}, {'index': 1, 'rows': [['a'], ['b']]}],
                         [{'index': 0}, {'index': 1, 'rows': [['a', 'b']]}],
                         [{'index': 0}, {'index': 1, 'rows': [[{}]]}]):
            with self.subTest(proposal=proposal), self.assertRaises(ValueError):
                parse_reply(suggestion({'changes': {'Plans': '수정'}, 'tables': proposal}), self.fields,
                            **self.attachments)


if __name__ == '__main__':
    unittest.main()
