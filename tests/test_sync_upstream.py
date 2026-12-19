"""Exercise the installed CLI against a temporary local Git remote."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import sync_upstream as selector


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.cache = self.base / 'cache'
        self.current = self.cache / 'current.json'
        self.repo = self.base / 'source'
        self.remote = self.base / 'remote.git'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('init', '-q', '--bare', '-b', 'main', str(self.remote))
        self.git('remote', 'add', 'origin', str(self.remote))
        for name in ('skill', 'knowledge'):
            shutil.copytree(ROOT / name, self.repo / name)
        for resources in selector.INTERFACE_FILES.values():
            for name in resources:
                path = self.repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, path)
        self.entry = self.repo / 'skill/SKILL.md'
        self.version = selector.validate_release(self.repo).version
        self.first = self.publish('initial')
        self.options = ['sync', '--json', '--cache-dir', str(self.cache), '--repo-url', self.remote.as_uri()]

    def git(self, *args):
        return subprocess.run(['git', '-c', 'user.name=Review Test', '-c', 'user.email=test@example.invalid',
                               '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false', *args],
                              cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def publish(self, message):
        self.git('add', '-A')
        self.git('commit', '-qm', message)
        self.git('push', '-q', 'origin', 'main')
        return self.git('rev-parse', 'HEAD')

    def advance(self):
        self.entry.write_text(self.entry.read_text().replace(self.version, '2.0.0'))
        return self.publish('next version')

    def cli(self, *args, fails=False):
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/sync_upstream.py'),
                                 *self.options, *map(str, args)], cwd=self.base,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2 if fails else 0, result.stderr or result.stdout)
        if fails:
            self.assertNotIn('Traceback', result.stderr)
            self.assertEqual(result.stdout, '')
            return result.stderr
        return json.loads(result.stdout)

    def test_download_cache_hit_update_and_rollback(self):
        first = self.cli()
        self.assertEqual(first['commit'], self.first, first)
        self.assertEqual(self.cli()['sync_status'], 'cache_hit')
        second = self.advance()
        self.assertEqual(self.cli()['commit'], second)
        self.assertEqual(json.loads(self.current.read_text())['previous']['commit'], self.first)
        self.git('push', '-q', '--force', 'origin', self.first + ':refs/heads/main')
        self.assertEqual(self.cli()['release_root'], first['release_root'])
        self.assertTrue((self.cache / 'snapshots' / second / 'root').is_dir())
        self.assertEqual(json.loads(self.current.read_text())['commit'], self.first)

    def test_annotated_lightweight_and_sha_pins_are_task_local(self):
        self.git('tag', '-a', 'v' + self.version, '-m', 'release')
        second = self.advance()
        self.git('tag', '2.0.0')
        self.git('push', '-q', '--tags', 'origin')
        self.assertEqual(self.cli('--version', self.version)['commit'], self.first)
        self.assertEqual(self.cli('--version', 'v2.0.0')['commit'], second)
        self.assertFalse(self.current.exists())
        self.cli()
        before = self.current.read_bytes()
        self.assertEqual(self.cli('--commit', self.first.upper())['commit'], self.first)
        self.assertEqual(self.cli('--offline', '--version', '2.0.0')['commit'], second)
        self.assertEqual(self.cli('--offline', '--commit', self.first)['commit'], self.first)
        self.assertEqual(self.current.read_bytes(), before)

    def test_exact_sha_download_and_bad_pins(self):
        self.assertEqual(self.cli('--commit', self.first)['commit'], self.first)
        for option, value in [('--commit', 'abc'), ('--commit', '../not-a-sha'),
                              ('--version', '1.4'), ('--version', '9.8.7'), ('--version', '')]:
            self.cli(option, value, fails=True)
        self.cli('--offline', '--commit', 'a' * 40, fails=True)
        self.cli('--offline', '--version', 'v9.9.9', fails=True)
        self.cli('--version', self.version, '--snapshot', ROOT, fails=True)
        self.assertFalse(self.current.exists())

    def test_inconsistent_or_ambiguous_tag(self):
        self.git('tag', 'v2.0.0')
        self.git('push', '-q', '--tags', 'origin')
        self.cli('--version', '2.0.0', fails=True)
        self.cli()
        self.cli('--version', '2.0.0', fails=True)
        self.advance()
        self.git('tag', '2.0.0')
        self.git('push', '-q', '--tags', 'origin')
        self.assertIn('multiple', self.cli('--version', '2.0.0', fails=True))

    def test_missing_remote_and_unwritable_cache(self):
        self.assertEqual(self.cli('--offline')['source'], 'bundled')
        self.cli()
        before = self.current.read_bytes()
        self.remote.rename(self.base / 'unavailable')
        fallback = self.cli()
        self.assertEqual(fallback['sync_status'], 'fallback')
        self.assertEqual(fallback['commit'], self.first)
        self.assertEqual(self.current.read_bytes(), before)
        blocked = self.base / 'blocked'
        blocked.touch()
        self.assertEqual(self.cli('--cache-dir', blocked)['source'], 'bundled')

    def test_legacy_snapshot_and_copied_install_offline(self):
        installed = self.base / 'installed entry'
        shutil.copytree(ROOT / 'skill', installed)
        (installed / '.nrs_root').write_text('NRS_ROOT=' + str(ROOT), encoding='utf-8-sig')
        record = self.cli('--skill-root', installed, '--offline')
        self.assertEqual(record['release_root'], str(ROOT))
        self.entry.write_text('---\nname: nature-review-studio\nversion: 1.4.1\nreferences:\n  - references/workflow.md\n---\n')
        (self.repo / 'skill/references/upstream-sync.md').unlink()
        self.assertEqual(self.cli('--snapshot', self.repo / 'skill')['version'], '1.4.1')
        self.assertFalse(self.current.exists())

    def test_corruption_recovers_previous_and_repairs_online(self):
        self.cli()
        second = self.advance()
        root = Path(self.cli()['release_root'])
        resource = root / 'skill/references/workflow.md'
        resource.write_text('unexpected change')
        self.assertEqual(self.cli('--offline')['commit'], self.first)
        self.cli('--offline', '--commit', second, fails=True)
        self.cli('--snapshot', root, fails=True)
        self.assertEqual(self.cli()['commit'], second)
        self.assertEqual(resource.read_bytes(), (self.repo / 'skill/references/workflow.md').read_bytes())
        self.assertEqual(len(list((self.cache / 'corrupt').iterdir())), 1)

    def test_pointer_replace_failure_keeps_last_release(self):
        self.cli()
        before = self.current.read_bytes()
        second = self.advance()
        self.cli('--commit', second)
        args = selector.build_parser().parse_args(self.options)
        with mock.patch.object(os, 'replace', side_effect=PermissionError('read only')):
            result = selector.sync(args)
        self.assertEqual(result['commit'], self.first)
        self.assertEqual(result['sync_status'], 'fallback')
        self.assertIn('read only', result['fallback_reason'])
        self.assertEqual(self.current.read_bytes(), before)
        self.assertFalse(list(self.cache.glob('.current.json.*.tmp')))
        self.assertEqual(self.cli()['commit'], second)

    def test_bad_release_never_becomes_active(self):
        self.cli()
        before = self.current.read_bytes()
        for name, content in [('scripts/render_review_md.py', None),
                              ('scripts/pdf_reader.py', 'def bad(:'),
                              ('knowledge/index_axes.json', '{}'),
                              ('knowledge/index_severity.json', 'invalid JSON'),
                              ('skill/references/workflow.md', ''),
                              ('skill/SKILL.md', self.entry.read_text().replace('nature-review-studio', 'wrong-name')),
                              ('skill/SKILL.md', self.entry.read_text().replace('  references:\n', '  references:\n    - references/missing.md\n'))]:
            with self.subTest(name=name):
                path = self.repo / name
                original = path.read_bytes()
                if content is None:
                    path.unlink()
                else:
                    path.write_text(content)
                invalid = self.publish('invalid ' + name)
                result = self.cli()
                self.assertEqual(result['sync_status'], 'fallback', result)
                self.assertEqual(result['commit'], self.first)
                self.assertEqual(self.current.read_bytes(), before)
                self.assertFalse((self.cache / 'snapshots' / invalid).exists())
                self.assertFalse(list(self.cache.glob('.staging-*')))
                path.write_bytes(original)

    def test_manifest_and_bundle_round_trip(self):
        manifest = self.repo / selector.RELEASE_MANIFEST_NAME
        manifest.write_text(json.dumps(selector.make_manifest(self.repo, self.first)))
        (self.repo / 'skill/.upstream-commit').write_text(self.first)
        result = self.cli('--release-root', self.repo)
        self.assertEqual(result['source'], 'bundled', result)
        self.assertEqual(result['commit'], self.first)
        self.assertFalse((self.cache / 'snapshots').exists())
        self.entry.write_text(self.entry.read_text() + '\nchanged')
        self.assertIn('integrity', self.cli('--snapshot', self.repo, fails=True))
        self.cli('--offline', '--release-root', self.repo, fails=True)

    def test_sha256_manifest_on_download_and_reuse(self):
        manifest = self.repo / selector.RELEASE_MANIFEST_NAME
        manifest.write_text(json.dumps(selector.make_manifest(self.repo, None)))
        valid = self.publish('with manifest')
        root = Path(self.cli()['release_root'])
        self.assertEqual(self.cli()['commit'], valid)
        self.entry.write_text(self.entry.read_text() + '\nundeclared change')
        self.publish('stale manifest')
        result = self.cli()
        self.assertIn('integrity', result['fallback_reason'])
        self.assertEqual(result['commit'], valid)
        (root.parent / 'manifest.json').write_text('{')
        self.assertEqual(self.cli('--offline')['source'], 'bundled')
        self.cli('--commit', valid, '--offline', fails=True)

    def test_offline_and_local_never_call_git(self):
        with mock.patch.object(selector, '_run_git', side_effect=AssertionError('unexpected Git call')):
            for opts in (['--offline'], ['--offline', '--version', self.version], ['--snapshot', str(ROOT)]):
                args = selector.build_parser().parse_args(self.options + opts)
                self.assertEqual(selector.sync(args)['release_root'], str(ROOT))

    def test_two_concurrent_callers_publish_once(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.cli(), range(2)))
        self.assertEqual({r['sync_status'] for r in results}, {'snapshot', 'cache_hit'})
        self.assertEqual(json.loads(self.current.read_text())['commit'], self.first)
        self.assertFalse((self.cache / 'corrupt').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
