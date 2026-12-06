"""The desktop audit accepts only reviewed advisories at reviewed versions, and fails closed on everything else."""
import datetime
import json
from pathlib import Path
import runpy
import subprocess
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
audit = SimpleNamespace(**runpy.run_path(str(ROOT / '.github/scripts/npm_audit.py')))
TODAY = datetime.date(2026, 12, 5)
GLOB = 'https://github.com/advisories/GHSA-c6wh-w8c3-cv3g'


def advisory(url, name, severity='moderate'):
    return {'source': 1, 'name': name, 'url': url, 'severity': severity, 'range': '<=14.0.5'}


def report(**entries):
    return {'auditReportVersion': 2, 'vulnerabilities': entries}


def glob_report():
    # The shape npm 10 prints: the advisory on the leaf, and dependents that only name it.
    return report(
        glob={'name': 'glob', 'severity': 'moderate', 'via': [advisory(GLOB, 'glob')]},
        rimraf={'name': 'rimraf', 'severity': 'moderate', 'via': ['glob']},
        **{'@electron/asar': {'name': '@electron/asar', 'severity': 'moderate', 'via': ['glob']}})


def lock(*paths):
    return {'packages': {'': {'name': 'freehand-desktop'}, **{path: {'version': v} for path, v in paths}}}


def test_reviewed_glob_7_passes_through_its_dependents():
    found = lock(('node_modules/glob', '7.2.3'), ('node_modules/rimraf/node_modules/glob', '7.2.3'))
    assert audit.problems(glob_report(), found, TODAY) == []


def test_an_unreviewed_glob_version_fails_even_for_the_accepted_advisory():
    found = lock(('node_modules/glob', '7.2.3'), ('node_modules/foo/node_modules/glob', '10.4.5'))
    assert audit.problems(glob_report(), found, TODAY) == [
        'GHSA-c6wh-w8c3-cv3g (glob): installed 10.4.5 was not reviewed for this exception']


def test_an_expired_exception_fails():
    found = lock(('node_modules/glob', '7.2.3'))
    assert 'expired' in audit.problems(glob_report(), found, datetime.date(2030, 1, 1))[0]


@pytest.mark.parametrize('severity', ['moderate', 'high', 'critical'])
def test_any_other_advisory_fails(severity):
    other = report(tar={'name': 'tar', 'severity': severity,
                        'via': [advisory('https://github.com/advisories/GHSA-xxxx-yyyy-zzzz', 'tar', severity)]})
    assert audit.problems(other, lock(('node_modules/tar', '6.0.0')), TODAY) == [
        'GHSA-xxxx-yyyy-zzzz (tar, %s) is not an accepted exception' % severity]


def test_the_accepted_id_cannot_cover_a_different_package():
    moved = report(other={'name': 'other', 'severity': 'moderate', 'via': [advisory(GLOB, 'other')]})
    assert audit.problems(moved, lock(), TODAY) == [
        'GHSA-c6wh-w8c3-cv3g (other, moderate) is not an accepted exception']


def test_low_severity_keeps_the_previous_moderate_threshold():
    low = report(x={'name': 'x', 'severity': 'low',
                    'via': [advisory('https://github.com/advisories/GHSA-low', 'x', 'low')]})
    assert audit.problems(low, lock(), TODAY) == []


@pytest.mark.parametrize('bad', [{}, {'error': {'code': 'ENOLOCK'}}, [], None])
def test_a_missing_or_failed_report_fails_closed(bad):
    assert audit.problems(bad, lock(), TODAY)[0].startswith('npm audit did not return a report')


def test_main_fails_when_npm_prints_no_json(tmp_path, monkeypatch, capsys):
    (tmp_path / 'package-lock.json').write_text(json.dumps(lock()))
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='', stderr='network down'))
    assert audit.main(str(tmp_path)) == 1
    assert 'network down' in capsys.readouterr().err


def test_every_exception_matches_the_locked_versions():
    # A lockfile update that changes an accepted package must revisit its exception.
    locked = json.loads((ROOT / 'desktop/package-lock.json').read_text())
    for ident, rule in audit.ACCEPTED.items():
        assert audit.installed(locked, rule['package']) <= rule['versions'], ident
