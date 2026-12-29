"""Exercise the embedded A4 editor in Chromium with an in-memory WebView bridge."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from check_editor_browser import browser_result

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'windows')]
from report_editor import TEMPLATE
from wr.preview_data import preview_state


BRIDGE = """
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:">
<script>
window.__WR_PREVIEW__ = true;
const messages = [];
window.chrome.webview = new EventTarget();
window.chrome.webview.postMessage = message => messages.push(message);
function send(data){ window.chrome.webview.dispatchEvent(new MessageEvent('message', {data})); }
</script>
"""

HARNESS = r"""
<script>
const checks = {};
window.addEventListener('error', event => { checks.scriptError = event.message; });
try {
  const {long, singles, paired} = __STATES__;
  const fields = {author:'', project:'', abstract:'', progress:'## 원문\n\n* 첫째\n', problems:'검토', plans:'할 일'};
  const documentId = 8;
  let state = long, revision = 0;
  function render(follow){
    send({type:'render', state:structuredClone(state), section:'plans', follow,
          document:documentId, revision:++revision,
          fields:state.capabilities.nativeForm ? {...fields, title:state.title} : undefined});
  }
  const sheet = document.getElementById('pages');
  const pane = document.querySelector('.workspace');
  document.body.style.cssText='width:420px;height:380px';
  checks.ready = messages[0].type === 'ready' && !sheet.children.length;
  render(true);
  checks.fit = pane.scrollWidth === pane.clientWidth && messages.at(-1).zoom < 50;
  checks.pages = messages.at(-1).count === sheet.children.length && sheet.children.length > 2;
  checks.pageSnapshot = messages.at(-1).document === documentId && messages.at(-1).revision === revision;
  checks.a4 = Array.from(sheet.children).every(page => Math.abs(page.offsetHeight - 840 * 297 / 174) < 2);
  const paragraphs = Array.from(sheet.querySelectorAll('[data-section="progress"] p'));
  checks.allText = paragraphs.map(p => p.textContent).join('').match(/한글/g).length === 7000;
  checks.follow = pane.scrollTop > 0 && !!sheet.querySelector('[data-section="plans"].current');
  checks.markdown = !!sheet.querySelector('.md-heading') && !!sheet.querySelector('s') &&
    !!sheet.querySelector('u') && !!sheet.querySelector('.display-math code.math');
  checks.noNavigation = !sheet.querySelector('a,img') && !!sheet.querySelector('.fig-ph');
  checks.metadata = sheet.querySelector('.rpt-sub').textContent.includes('#123') &&
    sheet.querySelector('.rpt-table').textContent.includes('3|4');
  const pageCount = sheet.children.length;
  send({type:'zoom',value:100});
  checks.zoom = pane.scrollWidth > pane.clientWidth && messages.at(-1).zoom === 100 &&
    messages.at(-1).count === pageCount && messages.at(-1).document === documentId &&
    messages.at(-1).revision === revision;
  pane.scrollTop = 180;
  state.title = '수정된 제목';
  render(false);
  checks.update = sheet.querySelector('.rpt-title').textContent === state.title && pane.scrollTop === 180;
  document.dispatchEvent(new KeyboardEvent('keydown',{key:'1',altKey:true}));
  document.dispatchEvent(new KeyboardEvent('keydown',{key:'s',ctrlKey:true}));
  checks.noBrowserControls = !document.querySelector('textarea,input[type=file]') &&
    !document.querySelector('.toolbar').offsetHeight && !document.querySelector('.palette').offsetHeight &&
    document.getElementById('toast').hidden;
  sheet.querySelector('[data-section="progress"] .box-title').click();
  checks.section = messages.at(-1).type === 'section' && messages.at(-1).section === 'progress';
  sheet.querySelector('.fig-ph').click();
  checks.figure = messages.at(-1).type === 'figure' && messages.at(-1).index === 0 &&
    messages.at(-1).path === 'figures/missing.png';
  send({type:'zoom',value:'fit'});
  checks.fitAgain = pane.scrollWidth === pane.clientWidth;
  state = singles;
  document.body.style.cssText='width:640px;height:1100px';
  render(true);
  pane.scrollTop = 0;
  render(true);
  checks.visibleSection = pane.scrollTop === 0;

  // A form edit must round-trip the raw Markdown, including the original
  // bullet and trailing whitespace that the rendered nodes do not contain.
  sheet.querySelector('.rpt-title').click();
  const title = document.querySelector('textarea');
  checks.openTitle = !!title && title.value === state.title;
  title.value = 'A4에서 바꾼 제목';
  title.dispatchEvent(new Event('input', {bubbles:true}));
  const edit = messages.findLast(m => m.type === 'edit');
  checks.editTitle = edit?.field === 'title' && edit.document === documentId &&
    edit.revision === revision && edit.before === state.title && edit.value === title.value;
  state.title = title.value;
  render(false);
  checks.keepEditor = document.activeElement === title && title.value === state.title;
  title.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true, isComposing:true}));
  checks.imeEnter = document.activeElement === title;
  title.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true, cancelable:true}));
  checks.closeTitle = !document.querySelector('textarea');
  render(false);
  sheet.querySelector('[data-section="progress"] .box-body-slice').click();
  const body = document.querySelector('textarea');
  checks.rawMarkdown = !!body && body.value === fields.progress;
  body.value += '* 둘째';
  body.dispatchEvent(new Event('input', {bubbles:true}));
  body.setSelectionRange(2, 4);
  const page = sheet.firstElementChild, beforeTheme = messages.length;
  send({type:'theme', dark:true});
  checks.darkEditor = getComputedStyle(document.body).backgroundColor === 'rgb(16, 21, 34)' &&
    getComputedStyle(body).backgroundColor === 'rgb(20, 27, 42)' && getComputedStyle(pane).colorScheme === 'dark';
  checks.lightPaper = getComputedStyle(page).backgroundColor === 'rgb(255, 255, 255)' &&
    getComputedStyle(page).colorScheme === 'light';
  send({type:'theme', dark:false});
  checks.restoreTheme = getComputedStyle(pane).colorScheme === 'light' &&
    getComputedStyle(document.body).backgroundColor === 'rgb(238, 241, 248)';
  checks.preserveEdit = page === sheet.firstElementChild && document.activeElement === body &&
    body.value === fields.progress + '* 둘째' && body.selectionStart === 2 && body.selectionEnd === 4 &&
    messages.length === beforeTheme;
  body.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}));
  const restored = messages.findLast(m => m.type === 'edit');
  checks.cancelText = restored?.field === 'progress' && restored.before === body.value &&
    restored.value === fields.progress && !document.querySelector('textarea');
  for(const key of ['z','y']){
    document.dispatchEvent(new KeyboardEvent('keydown', {key, ctrlKey:true, bubbles:true}));
    checks['history_' + key] = messages.at(-1).type === 'history' && messages.at(-1).redo === (key === 'y');
  }

  // Replacing a form with .tex must dismiss any active editor and leave
  // the original LaTeX in the host as the only writable source.
  sheet.querySelector('.rpt-title').click();
  state = {...singles, capabilities:{nativeForm:false, documentReadOnly:true}};
  render(false);
  const before = messages.length;
  sheet.querySelector('.rpt-title').click();
  sheet.querySelector('.fig-one').click();
  checks.sourceProtected = !document.querySelector('textarea,.drag-handle,.resize-handle') &&
    !messages.slice(before).some(m => ['edit','layout','figure'].includes(m.type));
  state = singles;

  function center(element){
    const r = element.getBoundingClientRect();
    return {clientX:r.left+r.width/2, clientY:r.top+r.height/2};
  }
  function gesture(handle, to, release = 'pointerup', duringDrag){
    const start = center(handle), count = messages.length;
    for(const type of ['pointerdown','pointermove',release]){
      handle.dispatchEvent(new PointerEvent(type, {
        bubbles:true, cancelable:true, pointerType:'mouse', pointerId:1, isPrimary:true,
        button:0, buttons:type === release ? 0 : 1, ...(type === 'pointerdown' ? start : to)
      }));
      if(duringDrag && type === 'pointermove') duringDrag();
    }
    return messages.slice(count).filter(m => m.type === 'layout');
  }
  function drag(handle, to){
    const posted = gesture(handle, to);
    if(posted.length !== 1 || posted[0].revision !== revision || posted[0].document !== documentId){
      throw Error('Expected one current layout');
    }
    const count = messages.length;
    handle.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true, detail:1, ...to}));
    if(messages.slice(count).some(m => m.type === 'figure')) throw Error('Drag also opened figure settings');
    return posted[0].layout;
  }
  const gap = idx => sheet.querySelector('.gap[data-gap-scope="outside"][data-gap-idx="'+idx+'"]');
  const handle = idx => sheet.querySelectorAll('.fig-col .drag-handle')[idx];
  const isGroup = (group, position, ...indices) => group?.position === position &&
    JSON.stringify(group.indices) === JSON.stringify(indices);
  render(false);
  checks.scaledGrips = handle(0).getBoundingClientRect().height >= 10 &&
    sheet.querySelector('.resize-handle').getBoundingClientRect().height >= 10;
  const nudge = center(handle(0));
  nudge.clientY += 2;
  checks.nudge = gesture(handle(0), nudge).length === 0;
  checks.home = gesture(handle(0), center(gap(state.flow.findIndex(e => e.type === 'figure')))).length === 0;
  const first = handle(0);
  checks.cancel = gesture(first, center(gap(0)), 'pointercancel', () => {
    render(false);
    checks.deferredRender = first.isConnected;
  }).length === 0 && !first.isConnected &&
    !document.querySelector('.drag-ghost') && !document.body.classList.contains('dragging-block');
  const moved = drag(handle(0), center(gap(0)));
  checks.move = moved.length === 2 && isGroup(moved[0], 'after_abstract', 0) &&
    isGroup(moved[1], 'after_problems', 1);

  for(const side of ['left','right']){
    render(false);
    const target = sheet.querySelectorAll('.fig-col')[1].querySelector('.merge-' + side);
    const merged = drag(sheet.querySelector('.fig-one'), center(target));
    checks['merge_' + side] = merged.length === 1 && isGroup(merged[0], 'after_problems',
      ...(side === 'left' ? [0,1] : [1,0]));
  }

  // Simulate the host reloading the accepted pair. A split must recover
  // both saved heights and place the dragged item before the CSV table.
  state = paired;
  render(false);
  checks.pairControls = sheet.querySelectorAll('.fig-block').length === 1 &&
    sheet.querySelectorAll('.fig-col .drag-handle').length === 2 && !sheet.querySelector('.resize-handle');
  const split = drag(handle(1), center(gap(state.flow.findIndex(entry => entry.type === 'table'))));
  checks.split = split.length === 2 && isGroup(split[0], 'after_problems', 0) &&
    isGroup(split[1], 'after_plans', 1) && split[0].heightMm === 45 && split[1].heightMm === 29;

  state = singles;
  render(false);
  const resize = sheet.querySelector('.resize-handle'), to = center(resize);
  to.clientY += sheet.querySelector('.fig-one').getBoundingClientRect().height * 15 / 45;
  const resized = drag(resize, to);
  checks.resizeAtFit = resized.length === 2 && isGroup(resized[0], 'after_progress', 0) &&
    resized[0].heightMm === 60 && resized[1].heightMm === 29;
  const beforeReset = messages.length;
  send({type:'reset'});
  send({type:'zoom', value:100});
  checks.noPagesAfterReset = messages.length === beforeReset;
} catch (error) { checks.error = String(error); }
document.body.append('@@' + JSON.stringify(checks) + '@@');
</script>
"""


def main():
    chrome = os.environ.get('WR_BROWSER') or next(
        (shutil.which(c) for c in ('google-chrome', 'chromium', 'chromium-browser') if shutil.which(c)), None)
    edge = Path(os.environ.get('PROGRAMFILES(X86)', 'C:/Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe'
    if not chrome and not edge.is_file():
        print('skip: no Chrome/Chromium/Edge')
        return 1 if os.environ.get('WR_REQUIRE_BROWSER') else 0
    state = preview_state({
        'title': '초안', 'abstract': '$$x^2$$',
        'Progress': '## 실험\n\n++표시++ ~~삭제~~ [설명](https://example.org/)\n\n' + '한글 ' * 7000,
        'Problems': '검토', 'Plans': '재시도',
        'tables': [{'rows': [['A', 'B'], ['1', '3|4']], 'caption': '측정'}],
        'figures': [{'file': 'figures/missing.png', 'caption': '미리보기'}],
    }, '2026-12-25', '123')
    figure = next(entry for entry in state['flow'] if entry['type'] == 'figure')
    figure['items'][0]['prev'] = 'https://example.org/not-an-image.png'
    short = {'title': '그림 배치', 'Progress': '## 원문\n\n* 첫째\n', 'Problems': '검토', 'Plans': '할 일',
             'tables': [{'rows': [['A'], ['1']], 'caption': '결과'}],
             'figures': [{'file': 'figures/a.png', 'position': 'after_progress', 'height_mm': 45},
                         {'file': 'figures/b.png', 'position': 'after_problems', 'height_mm': 29}]}
    states = {'long': state, 'singles': preview_state(short, '2026-12-25', '123')}
    for index, item in enumerate(short['figures']):
        item.update(pair_group='pair', pair_order=index, position='after_problems')
    states['paired'] = preview_state(short, '2026-12-25', '123')
    html = TEMPLATE.read_text(encoding='utf-8').replace('<head>', '<head>' + BRIDGE)
    harness = HARNESS.replace('__STATES__', json.dumps(states).replace('</', '<\\/'))
    with tempfile.TemporaryDirectory() as tmp:
        checks = browser_result(chrome or str(edge), Path(tmp) / 'preview.html',
                                html.replace('</body>', harness + '</body>'))
    for name, value in checks.items():
        print(name, value)
    return 0 if checks and all(v is True for v in checks.values()) else 1


if __name__ == '__main__':
    sys.exit(main())
