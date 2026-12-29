"""Request snapshots, guarded native form edits and local report conversations."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path

from . import core, preview_data
from .live_preview import TEXT_FIELDS


LABELS = {'title': '제목', 'author': '작성자', 'project': '프로젝트 / 팀', 'abstract': '요약',
          'selection': '선택 영역', 'figures': '그림 배치', 'tables': '표'}
SELECTION, SECTION, WHOLE, QUESTION, SOURCE = '선택 영역', '현재 항목', '보고서 전체', '질문만', 'LaTeX 검토'
GUIDELINES = (
    '이번 주 연구의 근거, 결과와 의미를 중심으로 작성한다. 단순 활동 나열과 반복을 줄인다. '
    '요약은 주요 변화를 간결하게, Progress는 새롭게 확인한 결과를, Problems는 미해결 문제와 영향을, '
    'Plans는 각 문제의 대응 방향과 검증할 내용을 담는다. 완료한 일과 계획, 본인과 타인의 기여를 구별한다. '
    '자료에 없는 수치나 결론을 만들지 않는다. 중요한 수치와 단위, 수식은 보존한다. '
    '기본 분량 목표는 A4 2쪽 이내이며 최종 분량은 PDF로 확인한다.'
)


@dataclass
class Snapshot:
    document: int
    scope: str
    fields: dict
    key: str = ''
    original: str = ''
    prefix: str = ''
    suffix: str = ''
    figures: list | None = None
    tables: list | None = None

    @property
    def label(self):
        return self.scope + (' · ' + LABELS.get(self.key, self.key) if self.key else '')

    def proposal(self, reply):
        """Build changes locally. Model output never supplies document identities or files."""
        changes = {}
        for key, value in reply.changes.items():
            if key not in self.fields or key not in (*TEXT_FIELDS, 'selection'):
                raise ValueError('요청 범위를 벗어난 수정입니다.')
            if key == 'selection':
                changes[self.key] = (self.original, self.prefix + value + self.suffix)
            else:
                changes[key] = (self.fields[key], value)
        if reply.layout is not None or reply.captions:
            figures = deepcopy(self.figures)
            for index, caption in reply.captions.items():
                figures[index]['caption'] = caption
            if reply.layout is not None:
                figures = preview_data.layout_figures(figures, reply.layout)
            changes['figures'] = (self.figures, figures)
        if reply.tables is not None:
            changes['tables'] = (self.tables, reply.tables)
        return {k: pair for k, pair in changes.items() if pair[0] != pair[1]}


def active_key(app):
    return list(app.texts)[app.editor_tabs.index('current')]


def capture(app, scope):
    app.preview.host.drain_messages()
    doc = app.preview.document
    if scope == QUESTION:
        return Snapshot(doc, scope, {})
    if app.source:
        if scope != SOURCE:
            raise ValueError('기존 LaTeX 문서는 검토만 가능합니다.')
        return Snapshot(doc, scope, {'LaTeX': app.texts['LaTeX'].get('1.0', 'end-1c')})
    if scope == WHOLE:
        values = app.preview_values()
        return Snapshot(doc, scope, {k: values[k] for k in TEXT_FIELDS},
                        figures=values['figures'], tables=values['tables'])
    key = active_key(app)
    if key == 'LaTeX' or scope not in (SECTION, SELECTION):
        raise ValueError('요약이나 본문 탭을 선택하세요.')
    text = app.texts[key]
    original = text.get('1.0', 'end-1c')
    if scope == SECTION:
        return Snapshot(doc, scope, {key: original}, key)
    selected = text.tag_ranges('sel')
    if not selected:
        raise ValueError('작성란에서 수정할 문장을 선택하고 Ctrl+K를 누르세요.')
    start, end = selected
    if text.compare(end, '>', 'end-1c'):
        end = text.index('end-1c')
    if not text.get(start, end).strip():
        raise ValueError('공백 외에 수정할 내용을 선택하세요.')
    return Snapshot(doc, scope, {'selection': text.get(start, end)}, key, original,
                    text.get('1.0', start), text.get(end, 'end-1c'))


def apply_changes(app, document, changes, *, undo=False):
    """Validate all targets before changing even one. Never save or build here."""
    app.preview.host.drain_messages()
    if app.source or app.preview.document != document:
        raise ValueError('다른 문서가 열려 있어 적용할 수 없습니다.')
    values = app.preview_values()
    for key, (before, after) in changes.items():
        if key not in values or values[key] != before:
            raise ValueError('요청 후 내용이 변경됐습니다. 현재 내용을 기준으로 다시 요청하세요.')
        values[key] = after
    if not undo:
        # Validate generated markup and attachments with the same converter as Save.
        core.form_source(values, app.config.get('allow_user_styles', False))
    for key, (_, value) in changes.items():
        if key in app.fields:
            app.fields[key].set(value)
        elif key in app.texts:
            widget = app.texts[key]
            widget.edit_separator()
            widget.replace('1.0', 'end-1c', value)
            widget.edit_separator()
        elif key == 'figures':
            app.figures = deepcopy(value)
        elif key == 'tables':
            app.tables = deepcopy(value)
    if not app.current_section():
        first = next((k for k in changes if k in app.texts), 'abstract')
        app.jump_to_section(first.lower(), focus=False)
    app.preview.refresh(delay=0)


def describe(key, value):
    """Readable attachment comparisons without exposing native metadata."""
    if key == 'figures':
        result = []
        order = ('after_abstract', 'after_progress', 'after_problems', 'after_plans')
        for position, label in zip(order, ('요약', 'Progress', 'Problems', 'Plans')):
            group = [f for f in value if f.get('position', 'after_plans') == position]
            seen = set()
            for fig in group:
                pair = fig.get('pair_group')
                if pair and pair in seen:
                    continue
                members = [f for f in group if f.get('pair_group') == pair] if pair else [fig]
                members.sort(key=lambda f: f.get('pair_order', 0))
                captions = ' | '.join((f.get('caption') or '설명 없음') + ' (' + Path(f['file']).name + ')'
                                      for f in members)
                height = '나란히 35 mm' if pair else f"{fig.get('height_mm', 45)} mm"
                result.append(f'{label} 뒤 · {height}\n{captions}')
                seen.add(pair)
        return '\n\n'.join(result)
    if key == 'tables':
        return '\n\n'.join(str(table.get('caption', '')) + '\n' + '\n'.join(
            ' | '.join(map(str, row)) for row in table['rows']) for table in value)
    return value


def read_reference(path):
    """Only extract the explicitly selected document, never its linked files."""
    path = Path(path)
    if path.stat().st_size > 12 * 1024 * 1024:
        raise ValueError('12 MB 이하의 참고 자료를 선택하세요.')
    if path.name.lower().endswith('.wr.json'):
        values = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(values, dict):
            raise ValueError('보고서 작성 파일을 읽을 수 없습니다.')
        contents = '\n\n'.join(f'{k}\n{values[k]}' for k in TEXT_FIELDS
                               if isinstance(values.get(k), str) and values[k].strip())
    elif path.suffix.lower() == '.pdf':
        from pypdf import PdfReader
        reader = PdfReader(path)
        if len(reader.pages) > 20:
            raise ValueError('20쪽 이하의 참고 보고서를 선택하세요.')
        contents = '\n\n'.join(page.extract_text() or '' for page in reader.pages)
    elif path.suffix.lower() in ('.txt', '.md', '.tex'):
        contents = path.read_text(encoding='utf-8-sig')
    else:
        raise ValueError('작성 파일, PDF, Markdown, 텍스트 또는 LaTeX를 선택하세요.')
    if not contents.strip() or len(contents) > 60000:
        raise ValueError('참고 자료의 본문은 1~60,000자여야 합니다. 스캔본은 텍스트로 변환하세요.')
    return contents


def history_path(report):
    key = hashlib.sha256(os.path.normcase(str(Path(report).resolve())).encode()).hexdigest()
    return core.STATE_ROOT / '.runtime' / 'ai-chat' / (key + '.json')


def load_history(report):
    path = history_path(report)
    if not path.exists():
        return []
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('로컬 대화 기록이 너무 큽니다.')
    items = json.loads(path.read_text(encoding='utf-8'))
    keys = ('provider', 'scope', 'question', 'answer')
    if not isinstance(items, list) or any(not isinstance(row, dict) or
            not all(isinstance(row.get(k), str) for k in keys) for row in items):
        raise ValueError('로컬 대화 기록을 읽을 수 없습니다.')
    return items[-40:]


def store_history(report, items):
    path = history_path(report)
    if items:
        rows = [{k: item[k] for k in ('provider', 'scope', 'question', 'answer', 'identity') if k in item}
                for item in items[-40:]]
        data = json.dumps(rows, ensure_ascii=False).encode('utf-8')
        while len(data) > 8 * 1024 * 1024 and len(rows) > 1:
            rows.pop(0)
            data = json.dumps(rows, ensure_ascii=False).encode('utf-8')
        if len(data) > 8 * 1024 * 1024:
            raise ValueError('대화의 길이가 로컬 저장 한도를 초과했습니다.')
        core.atomic_write(path, data)
    else:
        path.unlink(missing_ok=True)
