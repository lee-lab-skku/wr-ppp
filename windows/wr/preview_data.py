"""Project live form values into the A4 editor and apply native figure layouts."""
import base64
from collections import Counter
from copy import deepcopy
from functools import lru_cache
import math
import os
from pathlib import Path
import re
import stat
import uuid

from report_editor import preservation

from . import core, visual_editor


# Leave room for base64 expansion and copies of the message in the WebView.
_IMAGE_BUDGET = 12 * 1024 * 1024
_RASTER = re.compile(r'figures/[A-Za-z0-9_-]+\.(?:png|jpe?g)', re.ASCII | re.IGNORECASE)


@lru_cache(maxsize=8)
def _encoded_image(path, identity, modified, size):
    """Cache by file identity and revision, not by the report's text revision."""
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != identity or opened.st_mtime_ns != modified:
            return ''
        data = stream.read(size + 1)
    if len(data) != size:
        return ''
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        kind = 'png'
    elif data.startswith(b'\xff\xd8\xff'):
        kind = 'jpeg'
    else:
        return ''
    return f'data:image/{kind};base64,' + base64.b64encode(data).decode('ascii')


def _image(relative, form_file, pending, remaining):
    # A report is untrusted. Only the native file picker can supply an external
    # path. Never pass a local path or a user-provided URL to an img src.
    if not _RASTER.fullmatch(relative):
        return '', 0
    if relative in pending:
        path = Path(pending[relative])
    elif form_file:
        path = Path(form_file).parent / relative
    else:
        return '', 0
    try:
        folder = path.parent.lstat()
        if (not stat.S_ISDIR(folder.st_mode) or
                getattr(folder, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return '', 0
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 or info.st_size > remaining or
                getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return '', 0
        data = _encoded_image(path, (info.st_dev, info.st_ino), info.st_mtime_ns, info.st_size)
        return data, info.st_size if data else 0
    except OSError:
        return '', 0


def _table_header(lines, index):
    if index + 1 >= len(lines):
        return False
    cells = lines[index + 1].strip().strip('|').split('|')
    return all(re.fullmatch(r':?-{3,}:?', cell.strip()) for cell in cells)


def _blocks(text):
    """Give the A4 paginator a break opportunity between logical Markdown units."""
    text, _ = core.markdown_styles(text)
    text = re.sub(r'(?ms)^[ \t]*\$\$(.*?)\$\$[ \t]*$',
                  lambda m: '$$' + ' '.join(m[1].strip().splitlines()) + '$$', text)
    lines = text.splitlines()
    group, previous = [], ''
    for index, line in enumerate(lines):
        line = line.strip()
        if not line:
            kind = ''
        elif re.match(r'^#{1,6}\s', line) or line.startswith('$$'):
            kind = 'heading' if line.startswith('#') else 'math'
        elif re.match(r'^[-+*]\s', line):
            kind, line = 'bullet', '-' + line[1:]
        elif re.match(r'^\d+[.)]\s', line):
            kind, line = 'number', re.sub(r'^(\d+)\)', r'\1.', line)
        elif line.startswith('|') or ('|' in line and (previous == 'table' or _table_header(lines, index))):
            # Native Markdown accepts tables without the optional outer pipes.
            kind = 'table'
            if not line.startswith('|'):
                line = '|' + line
            if not line.endswith('|'):
                line += '|'
        else:
            kind = 'paragraph'
        if group and (kind != previous or kind in ('heading', 'math')):
            yield '\n'.join(group)
            group = []
        if kind:
            group.append(line)
        previous = kind
    if group:
        yield '\n'.join(group)


def _figures(items):
    """Preserve valid pairs, but still show a surviving member during edits."""
    figures = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        try:
            height = int(item.get('height_mm', 45))
        except (TypeError, ValueError, OverflowError):
            height = 45
        order = item.get('pair_order', 0)
        figures.append({
            'id': str(index), 'file': str(item.get('file', '')), 'caption': str(item.get('caption', '')),
            'position': str(item.get('position', 'after_plans')),
            'height_mm': height if 15 <= height <= 120 else 45,
            'pair_group': str(item.get('pair_group') or ''), 'pair_order': order if isinstance(order, int) else 0,
        })
    pairs = Counter((f['position'], f['pair_group']) for f in figures)
    for figure in figures:
        if pairs[figure['position'], figure['pair_group']] != 2:
            figure.pop('pair_group')
    return figures


def pair_group_for_position(group, position, occupied):
    """Older forms can reuse a pair name across different sections."""
    if not isinstance(group, str) or not group or (position, group) in occupied:
        return 'pair-' + uuid.uuid4().hex
    return group


def layout_figures(figures, layout):
    """Apply a complete permutation of existing figures, keeping file data native."""
    if not isinstance(layout, list) or any(not isinstance(item, dict) for item in figures):
        raise ValueError('그림 배치를 읽을 수 없습니다.')
    result, seen, pairs = [], set(), set()
    positions = ('after_abstract', 'after_progress', 'after_problems', 'after_plans')
    for row in layout:
        if not isinstance(row, dict) or row.get('position') not in positions:
            raise ValueError('그림 삽입 위치가 올바르지 않습니다.')
        position = row['position']
        indices = row.get('indices')
        if not isinstance(indices, list) or len(indices) not in (1, 2):
            raise ValueError('한 줄에 그림을 한 장 또는 두 장 배치하세요.')
        height = row.get('heightMm')
        if type(height) is not int or not 15 <= height <= 120:
            raise ValueError('그림 높이는 15~120 mm 사이의 정수여야 합니다.')
        members = []
        for index in indices:
            if type(index) is not int or not 0 <= index < len(figures) or index in seen:
                raise ValueError('그림 목록이 변경됐습니다. 배치를 다시 확인하세요.')
            seen.add(index)
            members.append(deepcopy(figures[index]))
        if len(members) == 2:
            left, right = members
            group = left.get('pair_group')
            if (group != right.get('pair_group')
                    or left.get('position', 'after_plans') != right.get('position', 'after_plans')):
                group = None
            group = pair_group_for_position(group, position, pairs)
            pairs.add((position, group))
            # Pair height is fixed by the template. Keep both solo heights for a split.
            for order, member in enumerate(members):
                member.update(pair_group=group, pair_order=order)
        else:
            single = members[0]
            single.pop('pair_group', None)
            single.pop('pair_order', None)
            if 'height_mm' in single or height != 45:
                single['height_mm'] = height
        for member in members:
            if 'position' in member or position != 'after_plans':
                member['position'] = position
            result.append(member)
    if len(seen) != len(figures):
        raise ValueError('배치에서 누락된 그림이 있습니다. 다시 확인하세요.')
    return result


def _week_start(date):
    try:
        return core.metadata(date)['week-start'] if date else ''
    except (ValueError, OverflowError, TypeError):
        return ''  # A date is often incomplete while typing.


def _prepare_preview(state, serial, document, pending=None):
    state['capabilities']['documentReadOnly'] = not state['capabilities']['nativeForm']
    state['serial'] = str(serial or '').strip()
    remaining = _IMAGE_BUDGET
    for entry in state['flow']:
        if entry['type'] == 'figure':
            for item in entry['items']:
                native = item.pop('native', None)
                if native:
                    item['index'] = int(native['id'])
                    item['heightMm'] = native['height_mm']
                item['prev'], used = _image(item['path'], document, pending or {}, remaining)
                remaining -= used
    return state


def preview_state(values, date, serial, form_file=None, pending_figures=None):
    """Render a snapshot without validating, saving or changing the native form."""
    fields = {key: str(values.get(key) or '') for key in
              ('title', 'author', 'project', 'abstract', 'Progress', 'Problems', 'Plans')}
    fields['figures'] = _figures(values.get('figures') or [])
    state = visual_editor.values_to_state(fields, _week_start(date))
    state.pop('nativeOriginal')
    state['abstract'] = '\n\n'.join(_blocks(state['abstract']))
    flow = []
    for entry in state['flow']:
        if entry['type'] == 'figure':
            flow.append(entry)
        else:
            # Empty sections need a box, without the editable placeholder heading.
            for part in list(_blocks(entry.get('text', ''))) or ['']:
                flow.append({'type': 'block', 'boxId': entry['boxId'], 'text': part})
    for table in values.get('tables') or []:
        if isinstance(table, dict) and isinstance(table.get('rows'), list):
            rows = [[str(cell) for cell in row] for row in table['rows'] if isinstance(row, list) and row]
            if rows:
                flow.append({'type': 'table', 'rows': rows, 'caption': str(table.get('caption', ''))})
    state['flow'] = flow
    return _prepare_preview(state, serial, form_file, pending_figures)


def tex_preview_state(text, date, serial, source):
    """Project the live source buffer without resolving inputs or invoking TeX."""
    message = '주간 보고서 형식을 읽을 수 없습니다. PDF 생성으로 확인하세요.'
    try:
        state = preservation.import_source(text, _week_start(date))
    except (ValueError, RecursionError) as error:
        raise ValueError(message) from error
    caps = state['capabilities']
    if caps['documentReadOnly'] or {'title', 'author', 'project'}.intersection(caps['lockedFields']):
        raise ValueError(message)
    caps['nativeForm'] = False
    # Omit the full source, comments and preamble. Visible protected nodes stay
    # readable as in the browser editor, without interpreting unknown commands.
    state.pop('preservation')
    flow = []
    box, start = None, 0
    for entry in state['flow']:
        if entry.get('role') == 'box-open':
            opening = entry['text']
            spans, _ = preservation.arguments(opening, len(r'\begin'), 2)
            box = opening[slice(*spans[1])].lower()
            start = len(flow)
        elif entry.get('role') == 'box-close' and len(flow) == start:
            flow.append({'type': 'block', 'boxId': box, 'text': ''})
        if entry.get('hidden') or (entry['type'] == 'opaque' and entry['text'] == r'\WRMarkdownBodyStyle'):
            continue
        if entry['type'] == 'block':
            entry['text'] = re.sub(r'^\\\[\s*(.*?)\s*\\\]$', r'$$\1$$', entry['text'])
        if entry['type'] == 'figure' and not math.isfinite(entry['heightMm']):
            raise ValueError(message)
        flow.append(entry)
    if not box:
        raise ValueError(message)
    state['flow'] = flow
    return _prepare_preview(state, serial, source)
