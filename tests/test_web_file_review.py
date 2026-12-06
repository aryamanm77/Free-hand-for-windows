"""User-level file matrix: real Chromium inputs and optional light/dark review screenshots, fully offline."""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import zlib
from zipfile import ZipFile

import pytest

from freehand import server
from browser_ui import click, key, review_screenshots
from repl_driver import wait_until
import test_web_e2e as e2e
import test_web_files as files
from test_web_preview import sample_pdf, menu_item

client = files.client
chrome_page = e2e.chrome_page
launches = files.launches

CASES = [
    ('index.html', 'HTML 页面', 'html'), ('readme.md', 'Markdown 文档', 'markdown'),
    ('chart.png', 'PNG 图片', 'image'), ('report.pdf', 'PDF 文档', 'pdf'),
    ('budget.csv', 'CSV 表格', 'csv'), ('results.tsv', 'TSV 表格', 'csv'),
    ('example.py', 'Python 代码', 'text'), ('app.js', 'JavaScript 代码', 'text'),
    ('config.json', 'JSON 配置', 'text'), ('run.log', '日志', 'text'), ('notes.txt', '纯文本', 'text'),
    ('document.docx', 'Word 文档', 'unavailable'), ('workbook.xlsx', 'Excel 工作簿', 'unavailable'),
    ('slides.pptx', 'PowerPoint 演示文稿', 'unavailable'), ('archive.zip', '压缩包', 'unavailable'),
    ('program.bin', '二进制文件', 'unavailable'),
]


def chart_png():
    width, height = 800, 360
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            color = (242, 247, 247)
            if 35 < x < 765 and y in (90, 160, 230, 300):
                color = (219, 229, 229)
            for i, top in enumerate((220, 180, 125, 70, 38)):
                if 70 + i * 140 < x < 155 + i * 140 and top < y < 300:
                    color = (42, 120 + i * 8, 129 + i * 6)
            raw.extend(color)

    def chunk(name, data):
        return struct.pack('!I', len(data)) + name + data + struct.pack('!I', zlib.crc32(name + data))

    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(bytes(raw))) + chunk(b'IEND', b''))


def office_examples(folder):
    rel_ns = 'http://schemas.openxmlformats.org/package/2006/relationships'
    doc_ns = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    sheet_ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    pres_ns = 'http://schemas.openxmlformats.org/presentationml/2006/main'
    draw_ns = 'http://schemas.openxmlformats.org/drawingml/2006/main'
    packages = {
        'document.docx': ('word/document.xml', {
            'word/document.xml': '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                                 '<w:body><w:p><w:r><w:t>Freehand file preview review</w:t></w:r></w:p></w:body>'
                                 '</w:document>',
        }, {'word/document.xml': 'wordprocessingml.document.main'}),
        'workbook.xlsx': ('xl/workbook.xml', {
            'xl/workbook.xml': f'<workbook xmlns="{sheet_ns}" xmlns:r="{doc_ns}"><sheets>'
                               '<sheet name="Review" sheetId="1" r:id="rId1"/></sheets></workbook>',
            'xl/_rels/workbook.xml.rels': f'<Relationships xmlns="{rel_ns}"><Relationship Id="rId1" '
                                        f'Type="{doc_ns}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
            'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{sheet_ns}"><sheetData><row r="1">'
                                      '<c r="A1" t="inlineStr"><is><t>File preview review</t></is></c>'
                                      '</row></sheetData></worksheet>',
        }, {'xl/workbook.xml': 'spreadsheetml.sheet.main', 'xl/worksheets/sheet1.xml': 'spreadsheetml.worksheet'}),
        'slides.pptx': ('ppt/presentation.xml', {
            'ppt/presentation.xml': f'<p:presentation xmlns:p="{pres_ns}" xmlns:r="{doc_ns}">'
                                    '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
                                    '<p:sldSz cx="9144000" cy="6858000"/>'
                                    '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>',
            'ppt/_rels/presentation.xml.rels': f'<Relationships xmlns="{rel_ns}"><Relationship Id="rId1" '
                                             f'Type="{doc_ns}/slide" Target="slides/slide1.xml"/></Relationships>',
            'ppt/slides/slide1.xml': f'<p:sld xmlns:p="{pres_ns}" xmlns:a="{draw_ns}"><p:cSld><p:spTree>'
                                    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                                    '<p:grpSpPr/><p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/>'
                                    '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr/>'
                                    '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>'
                                    '<a:t>File preview review</a:t></a:r></a:p></p:txBody>'
                                    '</p:sp></p:spTree></p:cSld></p:sld>',
        }, {'ppt/presentation.xml': 'presentationml.presentation.main',
            'ppt/slides/slide1.xml': 'presentationml.slide'}),
    }
    for name, (entry, parts, types) in packages.items():
        with ZipFile(folder / name, 'w') as archive:
            archive.writestr('_rels/.rels', f'<Relationships xmlns="{rel_ns}"><Relationship Id="rId1" '
                             f'Type="{doc_ns}/officeDocument" Target="{entry}"/></Relationships>')
            overrides = ''.join(f'<Override PartName="/{path}" '
                                f'ContentType="application/vnd.openxmlformats-officedocument.{kind}+xml"/>'
                                for path, kind in types.items())
            archive.writestr('[Content_Types].xml',
                             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                             'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                             + overrides + '</Types>')
            for path, content in parts.items():
                archive.writestr(path, content)


def write_examples(folder, app_origin):
    (folder / 'assets').mkdir()
    (folder / 'chart.png').write_bytes(chart_png())
    (folder / 'assets' / 'style.css').write_text('''
body{font:15px/1.65 system-ui;margin:0;color:#203e45;background:#f3f7f7;padding:32px}
header{font-size:11px;letter-spacing:2px;color:#527c81}h1{font-size:30px;line-height:1.3;margin:12px 0}
.lead{color:#5d777b}.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:22px 0}
article{background:white;border:1px solid #dfe9e8;border-radius:12px;padding:16px}
strong{display:block;font-size:26px;color:#147d80}small{color:#5e7779}img{width:100%;border-radius:8px}
h2{font-size:17px;margin-top:0}button{background:#167e83;color:white;border:0;border-radius:7px;padding:10px 16px}
#status{font-size:12px;color:#4a7877;margin-top:16px}@media(max-width:480px){body{padding:18px}}
''')
    (folder / 'assets' / 'data.json').write_text('{"ready":true}')
    (folder / 'assets' / 'app.mjs').write_text('''
const data = await fetch('./assets/data.json').then(r => r.json());
document.querySelector('#status').textContent = '本地 CSS、图片、ES 模块和 JSON 均已加载 · JavaScript 正常运行';
document.querySelector('button').onclick = () => document.querySelector('#clicks').textContent = '1';
let parentBlocked = false, cookieBlocked = false, apiBlocked = false;
try { parent.document.querySelector('body'); } catch { parentBlocked = true; }
try { document.cookie; } catch { cookieBlocked = true; }
try { await fetch(APP_ORIGIN + '/api/state'); } catch { apiBlocked = true; }
await new Promise(r => { const i = document.querySelector('img'); if (i.complete) r(); else i.onload = r; });
parent.postMessage({type:'file-preview-check', ready:data.ready, parentBlocked, cookieBlocked, apiBlocked,
  image:document.querySelector('img').naturalWidth,
  css:getComputedStyle(document.body).backgroundColor === 'rgb(243, 247, 247)'}, '*');
'''.replace('APP_ORIGIN', json.dumps(app_origin)))
    (folder / 'index.html').write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Freehand 文件预览验收</title>
<link rel="stylesheet" href="assets/style.css"><header>FREEHAND / FILE PREVIEW</header>
<h1>页面就该显示为页面。</h1><p class="lead">真实 HTML 渲染 · 本地相对资源 · 独立隔离环境</p>
<div class="stats"><article><strong>16</strong><small>种文件样例</small></article>
<article><strong>2</strong><small>种界面主题</small></article>
<article><strong id="clicks">0</strong><small>次按钮点击</small></article></div>
<article><h2>文件预览覆盖</h2><img src="chart.png" alt="示例覆盖图">
<p>HTML、Markdown、图片、PDF 和表格直接查看；代码保留源码。</p>
<button>测试页面交互</button><div id="status">正在加载本地资源…</div></article>
<script type="module" src="assets/app.mjs"></script></html>''')
    (folder / 'readme.md').write_text(
        '# 文件预览验收\n\n点击文件，看到它应该呈现的内容。\n\n'
        '## 已支持的预览\n\n| 类型 | 展示方式 |\n|---|---|\n'
        '| HTML | 渲染页面，可切换源码 |\n| Markdown | 排版文档，可切换源码 |\n'
        '| 图片 / PDF | 查看器 |\n| CSV / TSV | 表格 |\n\n'
        '## 操作\n\n- 在 Finder 中显示\n- 复制路径\n- 下载原始文件\n\n'
        '```python\nfrom pathlib import Path\nprint(Path("index.html").name)\n```\n')
    (folder / 'report.pdf').write_bytes(sample_pdf())
    for name, sep in (('budget.csv', ','), ('results.tsv', '\t')):
        rows = [('项目', '类型', '数量', '状态'), ('页面报告', 'HTML', '1', '通过'), ('设计图片', 'PNG', '3', '通过'),
                ('说明文档', 'Markdown', '2', '通过'), ('数据表格', 'CSV / TSV', '2', '通过')]
        (folder / name).write_text('\n'.join(sep.join(row) for row in rows))
    (folder / 'example.py').write_text('''"""Generate a report without leaving the conversation."""\n
from pathlib import Path\n\ndef report_title(path: Path) -> str:\n    return f"Review: {path.name}"\n\n
if __name__ == "__main__":\n    print(report_title(Path("index.html")))\n''')
    (folder / 'app.js').write_text('''// Previewing code must never execute it in Freehand.\n
export const types = ["html", "markdown", "image", "pdf", "csv"];\n\n
export function canPreview(type) {\n  return types.includes(type);\n}\n''')
    (folder / 'config.json').write_text(json.dumps({'project': 'Freehand', 'preview': True,
                                                   'types': ['html', 'markdown', 'image', 'pdf', 'csv'],
                                                   'nativeActions': ['browser', 'editor', 'finder']}, indent=2))
    (folder / 'run.log').write_text('10:00:00 INFO Starting local file preview checks\n'
                                  '10:00:01 INFO HTML resources loaded\n10:00:02 INFO Sandbox checks passed\n')
    (folder / 'notes.txt').write_text('文件预览测试笔记\n\n普通文本保持可读，不当成 HTML 执行。\n'
                                    '所有文件都可复制路径、下载，并在 Finder 中显示。\n')
    # Office containers are intentionally not interpreted by Freehand; no Office app is required for these checks.
    office_examples(folder)
    with ZipFile(folder / 'archive.zip', 'w') as archive:
        archive.writestr('README.txt', 'Offline file-preview fixture.')
    (folder / 'program.bin').write_bytes(b'\x00\xff\x01\x02Not an executable program')


@pytest.fixture()
def review(client, chrome_page):
    sid = client.request('/api/sessions', {})[1]['id']
    folder = client.hub.cwd / 'review'
    folder.mkdir()
    write_examples(folder, client.base)
    controller = client.hub.controller(sid)
    controller.agent.journal('user', text='请检查各类文件的预览和右键菜单。')
    links = '\n'.join(f'- [{label}](review/{name})' for name, label, _ in CASES)
    controller.agent.journal('assistant', text='## 文件预览验收\n\n'
                             '点击文件在 Freehand 中查看；右键可复制路径、下载或在 Finder 中显示。\n\n' + links)
    controller.mine()
    page = chrome_page
    page.set_viewport(1600, 1000)
    page.navigate(server.address(client.httpd, client.hub))
    page.eval(f'openSession({json.dumps(sid)})')
    page.wait_for('Boolean(log.querySelector(".file-open"))')
    page.eval("window.previewChecks = []; addEventListener('message', e => {"
              "if (e.source === document.querySelector('.preview-html')?.contentWindow "
              "&& e.data?.type === 'file-preview-check') previewChecks.push(e.data); });")
    return page, sid, folder


def right_click(page, selector):
    point = page.eval("(() => {const e=document.querySelector(" + json.dumps(selector) + ");"
                      "e.scrollIntoView({block:'center'}); const r=e.getBoundingClientRect();"
                      "return [r.x+r.width/2,r.y+r.height/2];})()")
    for kind in ('mousePressed', 'mouseReleased'):
        page.call('Input.dispatchMouseEvent', {'type': kind, 'button': 'right', 'clickCount': 1,
                                              'x': point[0], 'y': point[1]})
    page.wait_for('Boolean(document.querySelector(".pop"))')


def shot(page, name):
    if os.environ.get('FREEHAND_UI_SCREENSHOTS'):
        page.wait_for("!document.querySelector('.toast')")
        page.eval("freehandLanguage('zh')")
        review_screenshots(page, name)
        page.eval("freehandLanguage('en')")


def test_file_matrix_previews_menus_downloads_copy_and_finder(review, launches, tmp_path):
    page, sid, folder = review
    downloads = tmp_path / 'downloads'
    downloads.mkdir()
    page.call('Browser.setDownloadBehavior', {'behavior': 'allow', 'downloadPath': str(downloads)})
    page.eval("window.copiedPath=''; Object.defineProperty(navigator,'clipboard',"
              "{configurable:true,value:{writeText:async t=>{window.copiedPath=t}}})")
    for n, (name, label, kind) in enumerate(CASES, 1):
        selector = f'#log .file-open[data-file="review/{name}"]'
        count = len(launches)
        click(page, selector)
        if kind == 'image':
            page.wait_for("Boolean(document.querySelector('.picture-stage img')?.naturalWidth)")
            click(page, '.picture-zoom-in')
            click(page, '.picture-fit')
        else:
            page.wait_for('activeFile?.path === ' + json.dumps('review/' + name) + ' && !activeFile.loading')
            expected = {'html': '.preview-html', 'markdown': '.preview-markdown h1', 'pdf': '.preview-pdf',
                        'csv': '.data-table', 'text': '.preview-source code', 'unavailable': '.preview-unavailable'}
            page.wait_for(f"Boolean(activeFile.panel.querySelector({json.dumps(expected[kind])}))")
            if kind == 'html':
                page.wait_for('previewChecks.length === 1')
                assert page.eval('previewChecks[0]') == dict(type='file-preview-check', ready=True, parentBlocked=True,
                                                           cookieBlocked=True, apiBlocked=True, image=800, css=True)
                assert page.eval("document.querySelector('.preview-html').sandbox.value") == 'allow-scripts'
            if kind == 'csv':
                assert page.eval("activeFile.panel.querySelectorAll('tr').length") == 5
            if kind == 'pdf':
                page.eval('new Promise(r => setTimeout(r, 700))')
        assert len(launches) == count  # Previewing never launches a native app.
        page.eval("freehandLanguage('zh')")
        if kind == 'html':
            assert page.eval("document.querySelector('.preview-mode').textContent") == '源码'
        if kind == 'unavailable':
            assert '下载' in page.eval("document.querySelector('.preview-error').textContent")
        page.eval("freehandLanguage('en')")
        shot(page, f'{n:02d}-{kind}-{name.replace(".", "-")}-preview')
        if kind == 'image':
            key(page, 'Escape')
        right_click(page, selector)
        items = page.eval('[...document.querySelectorAll(".pop button")].map(b=>b.textContent)')
        assert {'Copy path', 'Download', 'Show in Finder'} <= set(items)
        assert ('Open in browser' in items) == (kind == 'html')
        editable = kind in ('html', 'markdown', 'text', 'csv')
        assert ('Open in editor' in items) == editable
        assert ('Open with default app' in items) == (name not in ('index.html', 'example.py', 'app.js',
                                                                'archive.zip', 'program.bin'))
        shot(page, f'{n:02d}-{kind}-{name.replace(".", "-")}-menu')
        menu_item(page, 'Copy path')
        page.wait_for('copiedPath === ' + json.dumps(str(folder / name)))
        right_click(page, selector)
        menu_item(page, 'Download')
        wait_until(lambda: (downloads / name).exists(), what=f'{name} download')
        assert (downloads / name).read_bytes() == (folder / name).read_bytes()
        right_click(page, selector)
        menu_item(page, 'Show in Finder')
        wait_until(lambda: len(launches) == count + 1, what='Finder command')
        assert launches[-1][0] == ['/usr/bin/open', '-R', str(folder / name)]
    assert not page.exceptions


def test_html_source_refresh_tabs_browser_actions_and_mobile(review, launches):
    page, sid, folder = review
    selector = '#log .file-open[data-file="review/index.html"]'
    click(page, selector)
    page.wait_for('previewChecks.length === 1')
    assert page.eval("document.querySelector('.preview-tools [aria-label=\"Open in browser\"]') !== null")
    click(page, '.preview-mode')
    assert '<script type="module"' in page.eval('activeFile.panel.textContent')
    shot(page, '17-html-source')
    click(page, '.preview-mode')
    page.wait_for('previewChecks.length === 2')
    page.eval('window.originalFrame = activeFile.panel.querySelector("iframe")')
    click(page, '#log .file-open[data-file="review/readme.md"]')
    page.wait_for("activeFile?.path === 'review/readme.md' && !activeFile.loading")
    click(page, selector)
    assert page.eval('activeFile.panel.querySelector("iframe") === originalFrame')
    (folder / 'assets' / 'data.json').write_text('{"ready":false}')
    click(page, '.preview-tools [aria-label="Refresh"]')
    page.wait_for('previewChecks.length === 3')
    assert page.eval('previewChecks[2].ready') is False
    for entry in ('toolbar', 'link', 'tab', 'more'):
        count = len(launches)
        if entry == 'toolbar':
            click(page, '.preview-tools [aria-label="Open in browser"]')
        else:
            if entry == 'link':
                right_click(page, selector)
            elif entry == 'tab':
                right_click(page, '.file-tab.current .tab-name')
            else:
                click(page, '.preview-tools [aria-haspopup]')
            menu_item(page, 'Open in browser')
        wait_until(lambda: len(launches) == count + 1, what='explicit browser command')
        assert launches[-1][0][0] == '/usr/bin/open'
        assert launches[-1][0][1].startswith('http://127.0.0.1:')
    click(page, '#log .file-open[data-file="review/example.py"]')
    page.wait_for("activeFile?.path === 'review/example.py' && !activeFile.loading")
    page.eval("localStorage.setItem('freehand.editor', JSON.stringify('cursor'))")
    right_click(page, '.file-tab.current .tab-name')
    menu_item(page, 'Open in editor')
    wait_until(lambda: len(launches) == 5, what='selected editor command')
    assert launches[-1][0] == ['/usr/bin/open', '-a', 'Cursor', str(folder / 'example.py')]
    click(page, selector)
    for width in (390, 320):
        page.set_viewport(width, 800)
        assert page.eval("document.documentElement.scrollWidth <= innerWidth")
        assert page.eval("document.querySelector('.preview-html').getBoundingClientRect().height > 600")
        shot(page, f'18-html-mobile-{width}')
    # The same isolated document is also rendered top-level, without requiring the app's auth cookie.
    url = page.eval('activeFile.data.preview_url')
    page.set_viewport(1000, 960)
    page.call('Page.navigate', {'url': url})
    page.wait_for("document.querySelector('#status')?.textContent.includes('正常运行')")
    click(page, 'button')
    assert page.eval('document.querySelector("#clicks").textContent') == '1'
    if os.environ.get('FREEHAND_UI_SCREENSHOTS'):
        import base64
        image = page.call('Page.captureScreenshot', {'format': 'png'})
        (Path(os.environ['FREEHAND_UI_SCREENSHOTS']) / '19-html-external-browser.png').write_bytes(
            base64.b64decode(image['data']))
    assert not page.exceptions
