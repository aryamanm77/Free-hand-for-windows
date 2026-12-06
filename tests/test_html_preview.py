"""HTML resources never share the application origin or gain the application's authority."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

import pytest

from freehand import html_preview, server
import test_web_files as files

client = files.client
launches = files.launches


def fetch(url, **kwargs):
    try:
        response = urlopen(Request(url, **kwargs), timeout=5)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, response.headers, response.read()


@pytest.fixture()
def document(client):
    sid = client.request('/api/sessions', {})[1]['id']
    folder = client.hub.cwd / 'site'
    folder.mkdir()
    name = '页面 #1 & draft.HTML'
    (folder / name).write_text('<!doctype html><h1>Document</h1><script>window.localOnly = true</script>')
    data = client.request(f'/api/sessions/{sid}/file-preview?path=' + quote('site/' + name))[1]
    return sid, folder, data


def test_html_gets_an_isolated_origin_but_source_and_download_stay_data(client, document):
    sid, folder, data = document
    assert data['kind'] == 'html' and data['can_browse'] and data['can_edit'] and not data['can_open']
    url = data['preview_url']
    assert urlsplit(url).netloc != urlsplit(client.base).netloc
    status, headers, body = fetch(url)
    assert status == 200 and body == (folder / data['name']).read_bytes()
    assert headers['Content-Type'] == 'text/html; charset=utf-8'
    policy = headers['Content-Security-Policy']
    assert "sandbox allow-scripts; default-src 'none'" in policy and 'allow-same-origin' not in policy
    assert "base-uri 'none'" in policy and "form-action 'none'" in policy
    assert headers['Access-Control-Allow-Origin'] == '*'
    assert 'Set-Cookie' not in headers and headers['Referrer-Policy'] == 'no-referrer'
    assert headers['Cache-Control'] == 'no-store' and headers['X-Content-Type-Options'] == 'nosniff'
    at = f'/api/sessions/{sid}'
    assert client.request(at + '/file-preview?path=' + quote('site/' + data['name']), token=False)[0] == 403
    headers, downloaded = client.raw(at + '/download?path=' + quote('site/' + data['name']))
    assert downloaded == body and headers['Content-Type'] == 'application/octet-stream'
    assert client.request('/api/state', headers={'Origin': 'null'})[0] == 403
    origin = urlsplit(url)._replace(path='', query='', fragment='').geturl()
    assert client.request('/api/state', headers={'Origin': origin})[0] == 403
    assert fetch(url, method='POST', data=b'{}')[0] == 501
    assert fetch(url, headers={'Host': 'foreign.example'})[0] == 403


def test_assets_are_relative_bounded_and_do_not_serve_other_files(client, document, monkeypatch):
    sid, folder, data = document
    base = data['preview_url'].rsplit('/', 1)[0] + '/'
    (folder / 'assets').mkdir()
    for name in ('style.css', 'main.js', 'module.mjs', 'data.json', 'picture.png', 'font.woff2', 'other.htm'):
        path = folder / 'assets' / name
        path.write_bytes(b'local resource')
        status, _, body = fetch(base + 'assets/' + name + '?v=2')
        assert status == 200 and body == b'local resource'
    for name in ('private.txt', '.env', 'auth.json', 'outside.css'):
        (client.hub.cwd / name).write_text('must not be served')
    (folder / 'secret.css').symlink_to(client.hub.cwd / 'outside.css')
    (folder / 'assets' / 'nested').symlink_to(client.hub.cwd, target_is_directory=True)
    (folder / 'private.txt').write_text('must not be served')
    (folder / '.hidden.json').write_text('{}')
    (folder / '.hidden-dir').mkdir()
    (folder / '.hidden-dir' / 'data.json').write_text('{}')
    for path in ('../outside.css', '%2e%2e/outside.css', '%2fetc/hosts', 'secret.css', 'private.txt',
                 'assets/nested/outside.css', 'assets/%2e%2e/%2e%2e/auth.json', '%00.css', '..%5coutside.css',
                 '', 'assets/', '/etc/hosts', 'missing.css', '.hidden.json', '.hidden-dir/data.json'):
        assert fetch(base + path)[0] == 404
    port_root = data['preview_url'].split('/', 3)[0:3]
    assert fetch('/'.join(port_root) + '/unknown/index.html')[0] == 404
    assert fetch('/'.join(port_root) + '/api/state')[0] == 404
    monkeypatch.setattr(html_preview, 'ASSET_MAX', 2)
    assert fetch(base + 'assets/main.js')[0] == 413


def test_native_browser_and_editor_actions_are_explicit_and_type_checked(client, document, launches, monkeypatch):
    sid, folder, data = document
    at = f'/api/sessions/{sid}/file-action'
    path = 'site/' + data['name']
    body = {'path': path, 'action': 'browser'}
    assert not launches
    assert client.request(at, body, token=False)[0] == 403
    assert client.request(at, body, headers={'Origin': 'null'})[0] == 403
    assert client.request(at, body)[0] == 200
    assert launches[-1][0] == ['/usr/bin/open', data['preview_url']]
    monkeypatch.setattr(server, 'sys', SimpleNamespace(platform='linux'))
    assert client.request(at, body)[0] == 200
    assert launches[-1][0] == ['xdg-open', data['preview_url']]
    monkeypatch.setattr(server, 'sys', SimpleNamespace(platform='win32'))
    opened = []
    monkeypatch.setattr(server.os, 'startfile', opened.append, raising=False)
    assert client.request(at, body)[0] == 200
    assert opened == [data['preview_url']]
    monkeypatch.setattr(server, 'sys', SimpleNamespace(platform='darwin'))
    seen = []
    real_run = subprocess.run

    def run(args, **kwargs):
        if args[0] in ('code', 'cursor', 'windsurf', 'zed'):
            seen.append(args)
            return subprocess.CompletedProcess(args, 0)
        return real_run(args, **kwargs)

    monkeypatch.setattr(server.subprocess, 'run', run)
    for editor, app in (('code', 'Visual Studio Code'), ('cursor', 'Cursor'), ('windsurf', 'Windsurf'), ('zed', 'Zed')):
        assert client.request(at, {'path': path, 'action': 'editor', 'editor': editor})[0] == 200
        assert launches[-1][0] == ['/usr/bin/open', '-a', app, str(folder / data['name'])]
    monkeypatch.setattr(server, 'sys', SimpleNamespace(platform='linux'))
    for editor in ('code', 'cursor', 'windsurf', 'zed'):
        assert client.request(at, {'path': path, 'action': 'editor', 'editor': editor})[0] == 200
        assert seen[-1] == [editor, str(folder / data['name'])]
    assert client.request(at, {'path': path, 'action': 'editor', 'editor': 'sh'})[0] == 415
    for name in ('file.py', 'run.sh', 'archive.zip', 'binary.bin', 'macro.docm', 'report.pdf'):
        (folder / name).write_bytes(b'test')
        body = {'path': 'site/' + name, 'action': 'browser'}
        assert client.request(at, body)[0] == 415
        body['action'] = 'editor'
        assert client.request(at, body)[0] == (200 if name in ('file.py', 'run.sh') else 415)
    assert len(launches) == 6 and len(seen) == 6


def test_preview_service_starts_lazily_and_closes_with_app(client, document):
    assert server.Hub(client.hub.cwd).html_previews.httpd is None
    service = client.hub.html_previews
    httpd = service.httpd
    assert httpd is not None
    client.httpd.server_close()
    assert service.httpd is None and not service.roots and httpd.socket.fileno() == -1
