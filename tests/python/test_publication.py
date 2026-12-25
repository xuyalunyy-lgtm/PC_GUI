"""Durable publication, including genuine Windows/POSIX process locks."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from infrastructure import publication as pub


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_CHILD = """
from pathlib import Path
import os, sys, time
from infrastructure import publication as p
registry, document, output = map(Path, sys.argv[1:4])
p._registry_path = lambda: registry
operation = sys.argv[4]
if operation == 'delivery-crash':
    original = p._apply
    def abort_package(journal, entry, index, registry):
        original(journal, entry, index, registry)
        if index == 1:
            os._exit(37)
    p._apply = abort_package
    names = ('.agent-gui/firmware-delivery.json', 'firmware/ui_generated.h', '\\u66f4\\u65b0\\u6e05\\u5355.md')
    p.publish_files({output/name: (p.file_digest(output/name), b'new package') for name in names}, output=output)
elif operation in ('crash', 'committed', 'crash-before', 'crash-after'):
    original = p._apply
    at = int(sys.argv[5]) if operation.startswith('crash-') else 2
    def apply(journal, entry, index, registry):
        if operation == 'crash-before' and index == at:
            os._exit(37)  # progress for this entry is durable, the entry is not applied
        original(journal, entry, index, registry)
        if operation in ('crash', 'crash-after') and index == at:
            os._exit(37)
    p._apply = apply
    if operation == 'committed':
        p._clean = lambda *a: os._exit(37)
    p.publish_files({
        document: (p.file_digest(document), b'new DSL'),
        output / 'a-replace.c': (p.file_digest(output / 'a-replace.c'), b'new generated'),
        output / 'b-delete.c': (p.file_digest(output / 'b-delete.c'), None),
        output / 'c-create.c': (None, b'created'),
    }, document=document, output=output)
elif operation in ('rollback-crash-delete', 'rollback-crash-replace'):
    deletion = operation.endswith('delete')
    path = output / ('b-delete.c' if deletion else 'a-replace.c')
    move, replace = p._move, p._replace
    def unsupported_link(*args, **kwargs):
        raise OSError(50, 'hard links not supported')
    def move_with_crash(source, target, **kwargs):
        if source == path:
            path.write_bytes(b'externally edited file')
        move(source, target, **kwargs)
        if target == path:
            os._exit(37)
    def replace_with_crash(source, target, backup):
        if source.suffix == '.new':
            target.write_bytes(b'externally edited file')
        replace(source, target, backup)
        if backup.suffix == '.undo':
            os._exit(37)
    p.os.link = unsupported_link
    p._move = move_with_crash
    p._replace = replace_with_crash
    p.publish_files({path: (p.file_digest(path), None if deletion else b'new generated')}, output=output)
elif operation == 'hold':
    ready, release = map(Path, sys.argv[5:7])
    def guard():
        ready.touch()
        for _ in range(200):
            if release.exists():
                return
            time.sleep(0.05)
        raise RuntimeError('no lock-test release received')
    p.publish_files({document: (p.file_digest(document), b'new DSL')}, document=document, guard=guard)
elif operation == 'compete':
    ready = Path(sys.argv[5])
    expected = p.file_digest(document)
    ready.touch()
    try:
        p.publish_files({document: (expected, b'racing DSL')}, output=output)
    except p.PublicationConflict:
        sys.exit(23)
"""


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.registry = self.root / 'private'
        patcher = patch.object(pub, '_registry_path', return_value=self.registry)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.output = self.root / 'output'
        self.output.mkdir()
        self.document = self.root / 'projects' / '文档.json'
        self.document.parent.mkdir()
        self.document.write_bytes(b'old DSL')
        self.replaced = self.output / 'a-replace.c'
        self.replaced.write_bytes(b'old generated')
        self.deleted = self.output / 'b-delete.c'
        self.deleted.write_bytes(b'obsolete')
        self.created = self.output / 'c-create.c'

    def _publish(self, files, **kwargs):
        pub.publish_files(files, document=self.document, output=self.output, **kwargs)

    def _files(self):
        return {
            self.document: (_digest(b'old DSL'), b'new DSL'),
            self.replaced: (_digest(b'old generated'), b'new generated'),
            self.deleted: (_digest(b'obsolete'), None),
            self.created: (None, b'created'),
        }

    def _clean(self):
        self.assertEqual(list(self.registry.iterdir()), [self.registry / 'publish.lock'])
        self.assertEqual(list(self.root.rglob(pub._WORK_PREFIX + '*')), [])

    def _child(self, operation, *args, document=None):
        return subprocess.Popen([
            sys.executable, '-c', _CHILD, str(self.registry), str(document or self.document),
            str(self.output), operation, *map(str, args),
        ], cwd=Path(__file__).resolve().parents[2], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def _reap(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)

    def _crash(self, operation='crash', *args):
        process = self._child(operation, *args)
        self.addCleanup(self._reap, process)
        _, errors = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 37, errors.decode(errors='replace'))

    def test_digest_is_raw_and_only_absence_is_none(self):
        self.assertIsNone(pub.file_digest(self.created))
        self.created.write_bytes(b'\r\n\xff')
        self.assertEqual(pub.file_digest(self.created), _digest(b'\r\n\xff'))
        with self.assertRaises(ValueError):
            pub.file_digest(self.output)
        with patch.object(Path, 'open', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                pub.file_digest(self.created)

    def test_asset_transfer_refuses_source_changed_after_user_confirmation(self):
        source = self.root / 'confirmed.png'
        source.write_bytes(b'confirmed')
        expected = pub.file_digest(source)
        source.write_bytes(b'different')
        with self.assertRaises(pub.PublicationConflict):
            self._publish({self.created: (None, source), self.document: (pub.file_digest(self.document), b'new DSL')},
                          source_digests={self.created: expected})
        self.assertFalse(self.created.exists())
        self.assertEqual(self.document.read_bytes(), b'old DSL')

    def test_in_place_asset_is_verified_without_replacing_it(self):
        old = pub.file_digest(self.replaced)
        identity = self.replaced.stat().st_ino
        self._publish({self.replaced: (old, self.replaced)}, source_digests={self.replaced: old})
        self.assertEqual(identity, self.replaced.stat().st_ino)
        self.replaced.write_bytes(b'changed')
        with self.assertRaises(pub.PublicationConflict):
            self._publish({self.replaced: (old, self.replaced)}, source_digests={self.replaced: old})

    def test_dsl_inside_output_commits_last_and_success_leaves_no_metadata(self):
        self.document.rename(self.output / '00-project.json')
        self.document = self.output / '00-project.json'
        actual = []
        original = pub._apply

        def capture(journal, entry, index, registry):
            actual.append(entry.target)
            self.assertTrue(journal.directory(entry.target.parent).is_dir())
            original(journal, entry, index, registry)

        with patch.object(pub, '_apply', side_effect=capture):
            self._publish(self._files())
        self.assertEqual(actual, [self.replaced, self.deleted, self.created, self.document])
        self.assertEqual(self.document.read_bytes(), b'new DSL')
        self.assertEqual(self.replaced.read_bytes(), b'new generated')
        self.assertEqual(self.created.read_bytes(), b'created')
        self.assertFalse(self.deleted.exists())
        self._clean()

    def test_guard_and_noop_intents_are_checked_before_writing(self):
        staged = self.root / 'staged'
        staged.write_bytes(b'old generated')

        def concurrent_edit():
            self.assertEqual(self.document.read_bytes(), b'old DSL')
            self.replaced.write_bytes(b'user edit')

        with self.assertRaises(pub.PublicationConflict):
            self._publish({self.document: (_digest(b'old DSL'), b'new DSL'),
                           self.replaced: (_digest(b'old generated'), staged)}, guard=concurrent_edit)
        self.assertEqual(self.document.read_bytes(), b'old DSL')
        self.assertEqual(self.replaced.read_bytes(), b'user edit')
        self._clean()
        with self.assertRaises(pub.PublicationConflict):
            self._publish({self.replaced: (None, None)})
        with self.assertRaisesRegex(ValueError, 'rejected'):
            self._publish({}, guard=self._reject)
        self._clean()

    @staticmethod
    def _reject():
        raise ValueError('rejected')

    def test_precondition_failure_creates_no_destination_tree(self):
        output = self.root / 'missing' / 'out'
        with self.assertRaisesRegex(ValueError, 'rejected'):
            pub.publish_files({output / 'nested' / 'code.c': (None, b'new')}, output=output, guard=self._reject)
        self.assertFalse(output.parent.exists())
        self._clean()

    def test_mid_commit_failure_rolls_back_and_releases_lock(self):
        original = pub._apply

        def fail_on_dsl(journal, entry, index, registry):
            if entry.target == self.document:
                raise PermissionError('locked DSL')
            original(journal, entry, index, registry)

        with patch.object(pub, '_apply', side_effect=fail_on_dsl):
            with self.assertRaisesRegex(PermissionError, 'locked DSL'):
                self._publish(self._files())
        self.assertEqual(self.document.read_bytes(), b'old DSL')
        self.assertEqual(self.replaced.read_bytes(), b'old generated')
        self.assertEqual(self.deleted.read_bytes(), b'obsolete')
        self.assertFalse(self.created.exists())
        self._clean()
        self._publish(self._files())
        self._clean()

    @unittest.skipUnless(os.name == 'nt', 'requires Windows sharing modes')
    def test_windows_read_handle_blocks_dsl_commit_until_closed(self):
        # The CRT grants read/write sharing but not delete sharing, unlike a
        # participating publisher. Earlier output must roll back on failure.
        with patch.object(pub.os, 'link', side_effect=OSError(errno.ENOTSUP, 'hard links not supported')) as link:
            with self.document.open('rb'):
                with self.assertRaises(OSError) as error:
                    self._publish(self._files())
            link.assert_not_called()
        self.assertNotIsInstance(error.exception, pub.RecoveryRequired)
        self.assertEqual(self.document.read_bytes(), b'old DSL')
        self.assertEqual(self.replaced.read_bytes(), b'old generated')
        self.assertEqual(self.deleted.read_bytes(), b'obsolete')
        self.assertFalse(self.created.exists())
        self._clean()

    @unittest.skipUnless(os.name == 'nt', 'requires Windows moves')
    def test_windows_interrupted_rollback_keeps_captured_external_bytes(self):
        captured = b'externally edited file'
        for operation, target in (('rollback-crash-delete', self.deleted), ('rollback-crash-replace', self.replaced)):
            with self.subTest(operation=operation):
                self._crash(operation)
                self.assertEqual(target.read_bytes(), captured)
                path, = self.registry.glob('*.json')
                entry, = json.loads(path.read_bytes())['entries']
                self.assertEqual(entry['captured'], _digest(captured))
                self.assertEqual(list(self.output.glob(pub._WORK_PREFIX + '*/*.old')), [])

                # A second writer can change the restored target while the
                # process is down. A missing backup alone is not proof.
                target.write_bytes(b'new external content')
                with self.assertRaisesRegex(pub.RecoveryRequired, 'Restored publication target changed'):
                    pub.recover_publication(output=self.output)
                self.assertEqual(target.read_bytes(), b'new external content')
                target.write_bytes(captured)
                with patch.object(pub.os, 'link', side_effect=OSError(errno.ENOTSUP, 'hard links not supported')) as link:
                    pub.recover_publication(output=self.output)
                    link.assert_not_called()
                self.assertEqual(target.read_bytes(), captured)
                self._clean()

    @unittest.skipUnless(os.name == 'nt', 'requires Windows moves')
    def test_windows_rollback_does_not_replace_late_collision_at_deleted_path(self):
        self._crash()
        move = pub._move

        def collide(source, target, **kwargs):
            if target == self.deleted:
                with target.open('xb') as file:
                    file.write(b'external occupant')
            move(source, target, **kwargs)

        with patch.object(pub.os, 'link', side_effect=OSError(errno.ENOTSUP, 'hard links not supported')) as link:
            with patch.object(pub, '_move', side_effect=collide):
                with self.assertRaises(pub.RecoveryRequired):
                    pub.recover_publication(output=self.output)
            self.assertEqual(self.deleted.read_bytes(), b'external occupant')
            backup, = self.output.glob(pub._WORK_PREFIX + '*/1.old')
            self.assertEqual(backup.read_bytes(), b'obsolete')
            self.deleted.rename(self.output / 'external.c')
            pub.recover_publication(output=self.output)
            link.assert_not_called()
        self.assertEqual(self.deleted.read_bytes(), b'obsolete')
        self.assertEqual((self.output / 'external.c').read_bytes(), b'external occupant')
        self._clean()

    def test_dead_publisher_is_discoverable_from_each_anchor(self):
        for anchor in ({'document': self.document}, {'output': self.output}):
            with self.subTest(anchor=anchor):
                self._crash()
                self.assertEqual(self.replaced.read_bytes(), b'new generated')
                self.assertEqual(self.document.read_bytes(), b'old DSL')
                pub.recover_publication(**anchor)
                self.assertEqual(self.replaced.read_bytes(), b'old generated')
                self.assertEqual(self.deleted.read_bytes(), b'obsolete')
                self.assertFalse(self.created.exists())
                self._clean()

    def test_crashed_delivery_restores_sources_guide_and_comparison_baseline(self):
        self.output = self.root / 'full-delivery'
        files = [self.output / name for name in
                 ('.agent-gui/firmware-delivery.json', 'firmware/ui_generated.h', '更新清单.md')]
        for path in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'old package')
        self._crash('delivery-crash')
        self.assertEqual(files[0].read_bytes(), b'new package')
        self.assertEqual(files[2].read_bytes(), b'old package')
        pub.recover_publication(output=self.output)
        self.assertTrue(all(path.read_bytes() == b'old package' for path in files))
        self.assertEqual(self.document.read_bytes(), b'old DSL')
        self._clean()

    def _assert_rolled_back(self):
        self.assertEqual(self.document.read_bytes(), b'old DSL')
        self.assertEqual(self.replaced.read_bytes(), b'old generated')
        self.assertEqual(self.deleted.read_bytes(), b'obsolete')
        self.assertFalse(self.created.exists())

    def test_crash_before_or_after_any_entry_rolls_back_every_applied_entry(self):
        # Entries commit in order a-replace, b-delete, c-create, then the document.
        for index in range(4):
            for phase in ('before', 'after'):
                with self.subTest(index=index, phase=phase):
                    self._crash('crash-' + phase, index)
                    progress, = self.registry.glob('*.progress')
                    self.assertEqual(progress.read_bytes(), b''.join(b'%08d\n' % i for i in range(1, index + 1)))
                    pub.recover_publication(output=self.output)
                    self._assert_rolled_back()
                    self._clean()

    def test_progress_log_tolerates_only_a_torn_final_record(self):
        self._crash('crash-after', 2)
        progress, = self.registry.glob('*.progress')
        progress.write_bytes(progress.read_bytes() + b'0000')  # the next append was cut short
        self.assertEqual(pub._load_journal(progress.with_suffix('.json'), self.registry).attempt, 2)
        pub.recover_publication(document=self.document)
        self._assert_rolled_back()
        self._clean()

        for damaged in (b'00000001\n00000003\n', b'00000001\nxxxxxxxx\n00000002\n',
                        b'00000001\n00000002\n00000003\n00000004\n'):
            with self.subTest(damaged=damaged):
                self._crash('crash-after', 2)
                progress, = self.registry.glob('*.progress')
                progress.write_bytes(damaged)
                with self.assertRaises(pub.RecoveryRequired):
                    pub.recover_publication(output=self.output)
                progress.write_bytes(b'00000001\n00000002\n')
                pub.recover_publication(output=self.output)
                self._assert_rolled_back()
                self._clean()

    def test_journal_from_before_the_progress_log_still_recovers(self):
        self._crash('crash-after', 2)
        progress, = self.registry.glob('*.progress')
        journal = progress.with_suffix('.json')
        data = json.loads(journal.read_bytes())
        data['attempt'] = 2  # the former format persisted every attempt in the journal itself
        journal.write_bytes(json.dumps(data).encode())
        progress.unlink()
        pub.recover_publication(output=self.output)
        self._assert_rolled_back()
        self._clean()

    def test_journal_is_rewritten_a_constant_number_of_times(self):
        persisted = []
        original = pub._Journal.persist

        def persist(journal, registry):
            persisted.append(journal.name)
            original(journal, registry)

        with patch.object(pub._Journal, 'persist', persist):
            for count in (3, 40):
                files = {self.output / f'many{count}' / f'{i:02d}.c': (None, b'%d' % i) for i in range(count)}
                pub.publish_files(files, output=self.output)
                self._clean()
        # prepare, workspaces, active and clean: per publication, never per file.
        first, second = persisted[0], persisted[-1]
        self.assertEqual(persisted.count(first), persisted.count(second))
        self.assertLessEqual(persisted.count(second), 4)

    def test_cleanup_after_durable_commit_never_reverts_delivery(self):
        self._crash('committed')
        pub.recover_publication(output=self.output)
        self.assertEqual(self.document.read_bytes(), b'new DSL')
        self.assertEqual(self.replaced.read_bytes(), b'new generated')
        self.assertFalse(self.deleted.exists())
        self.assertEqual(self.created.read_bytes(), b'created')
        self._clean()

    def test_recovery_preserves_third_party_edits_and_other_entries_roll_back(self):
        self._crash()
        self.replaced.write_bytes(b'third party')
        # Even identical post-image bytes do not authorize deleting a different inode.
        copy = self.created.with_name('copy')
        copy.write_bytes(self.created.read_bytes())
        os.replace(copy, self.created)
        with self.assertRaises(pub.RecoveryRequired):
            pub.recover_publication(output=self.output)
        self.assertEqual(self.replaced.read_bytes(), b'third party')
        self.assertEqual(self.created.read_bytes(), b'created')
        self.assertEqual(self.deleted.read_bytes(), b'obsolete')
        self.assertEqual(len(list(self.registry.glob('*.json'))), 1)
        # Manual resolution lets the next recovery clean up.
        self.replaced.write_bytes(b'old generated')
        self.created.unlink()
        pub.recover_publication(document=self.document)
        self._clean()

    def test_replacement_race_restores_captured_third_party_bytes(self):
        replace = pub._replace
        raced = False

        def race(source, target, backup):
            nonlocal raced
            if not raced and target == self.replaced:
                target.write_bytes(b'third party')
                raced = True
            replace(source, target, backup)

        with patch.object(pub, '_replace', side_effect=race):
            with self.assertRaises(pub.PublicationConflict):
                self._publish(self._files())
        self.assertEqual(self.replaced.read_bytes(), b'third party')
        self.assertEqual(self.deleted.read_bytes(), b'obsolete')
        self.assertEqual(self.document.read_bytes(), b'old DSL')
        self._clean()

    def test_locked_rollback_retains_the_pending_journal(self):
        self._crash()
        if os.name == 'nt':
            with self.replaced.open('rb'):
                with self.assertRaises(pub.RecoveryRequired):
                    pub.recover_publication(document=self.document)
        else:
            replace = pub._replace

            def locked(source, target, backup):
                if target == self.replaced:
                    raise PermissionError('locked replacement')
                replace(source, target, backup)

            with patch.object(pub, '_replace', side_effect=locked):
                with self.assertRaisesRegex(pub.RecoveryRequired, 'locked replacement'):
                    pub.recover_publication(document=self.document)
        self.assertEqual(self.replaced.read_bytes(), b'new generated')
        pub.recover_publication(output=self.output)
        self.assertEqual(self.replaced.read_bytes(), b'old generated')
        self._clean()

    def test_untrusted_project_metadata_and_out_of_scope_targets(self):
        fake_dir = self.output / (pub._WORK_PREFIX + '0' * 32)
        fake_dir.mkdir()
        fake = fake_dir / 'manifest.json'
        fake.write_text(json.dumps({'target': str(self.document)}), encoding='utf-8')
        pub.recover_publication(output=self.output)
        self.assertTrue(fake.is_file())
        for path in (fake, self.document, self.output, self.registry / 'publish.lock'):
            with self.subTest(path=path):
                with self.assertRaises(pub.PublicationConflict):
                    pub.publish_files({path: (None, b'bad')}, output=self.output)
        self.assertEqual(self.document.read_bytes(), b'old DSL')

    def test_recovery_refuses_replaced_target_directory(self):
        self._crash()
        old_output = self.output.with_name('moved')
        self.output.rename(old_output)
        self.output.mkdir()
        self.replaced.write_bytes(b'new generated')
        with self.assertRaises(pub.RecoveryRequired):
            pub.recover_publication(output=self.output)
        self.assertEqual(self.replaced.read_bytes(), b'new generated')
        self.replaced.unlink()
        self.output.rmdir()
        old_output.rename(self.output)
        pub.recover_publication(document=self.document)
        self._clean()

    def test_symlink_containment_is_not_lexical(self):
        link = self.output / 'redirected'
        if os.name == 'nt':
            # Directory junctions exercise reparse-point containment without
            # requiring administrator privileges or Developer Mode.
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(self.document.parent)],
                           check=True, capture_output=True)
        else:
            link.symlink_to(self.document.parent, target_is_directory=True)
        with self.assertRaises(pub.PublicationConflict):
            pub.publish_files({link / self.document.name: (_digest(b'old DSL'), b'unsafe')}, output=self.output)
        self.assertEqual(self.document.read_bytes(), b'old DSL')

    def test_os_lock_serializes_document_and_output_publishers(self):
        document = self.output / 'project.json'
        document.write_bytes(b'old DSL')
        ready, release = self.root / 'ready', self.root / 'release'
        winner = self._child('hold', ready, release, document=document)
        self.addCleanup(self._reap, winner)
        self._wait_ready(ready, winner)
        competing = self.root / 'competing'
        loser = self._child('compete', competing, document=document)
        self.addCleanup(self._reap, loser)
        self._wait_ready(competing, loser)
        with self.assertRaises(subprocess.TimeoutExpired):
            loser.wait(timeout=0.25)
        self.assertEqual(document.read_bytes(), b'old DSL')
        release.touch()
        _, errors = winner.communicate(timeout=15)
        self.assertEqual(winner.returncode, 0, errors.decode(errors='replace'))
        _, errors = loser.communicate(timeout=15)
        self.assertEqual(loser.returncode, 23, errors.decode(errors='replace'))
        self.assertEqual(document.read_bytes(), b'new DSL')
        self._clean()

    def _wait_ready(self, path, process):
        import time

        deadline = time.monotonic() + 10
        while not path.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if not path.exists():
            self._reap(process)
            self.fail(f'child did not create ready marker: {path}')


if __name__ == '__main__':
    unittest.main()
