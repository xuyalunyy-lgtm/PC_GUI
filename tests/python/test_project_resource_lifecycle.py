"""Consumer-facing R2 cases: Save As is one publication of JSON and original images."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from application.document_lifecycle import RecoveryStore
from application.editor_core import empty_project
from application.editor_service import EditorService
from infrastructure.project_assets import iter_asset_refs


class PortableProjectTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.recovery = self.root / 'recovery'
        self.shared = self.root / 'legacy'
        self.bundled = self.root / 'builtin'
        self.shared.mkdir()
        self.bundled.mkdir()
        registry = patch('infrastructure.publication._registry_path', return_value=self.root / 'registry')
        registry.start()
        self.addCleanup(registry.stop)
        with patch('application.editor_service.RecoveryStore', side_effect=lambda: RecoveryStore(root=self.recovery)):
            self.editor = EditorService()
        self.addCleanup(self.editor.shutdown_lifecycle)
        self.editor._set_project_assets(replace(self.editor._resources, bundled_dir=self.bundled, legacy_dir=self.shared,
                                                builtin_names=frozenset({'default.png'})))
        self.editor.new_blank_project()

    def _project(self, *, component_image=False):
        project = empty_project()
        project['pages'][0]['widgets'] = [{'id': 'hero', 'type': 'image', 'asset': 'scene.png', 'width': 30, 'height': 20}]
        if component_image:
            project['components'] = [{'name': 'status', 'width': 24, 'height': 24,
                                       'widgets': [{'id': 'indicator', 'type': 'image', 'asset': 'nested/status.gif'}]}]
            project['pages'][0]['widgets'].append({'id': 'panel', 'type': 'component', 'component': 'status'})
        return project

    def _open(self, project):
        document = self.root / '原工程' / 'main.json'
        document.parent.mkdir()
        document.write_text(json.dumps(project, ensure_ascii=False), encoding='utf-8')
        result = self.editor._command_open_file({'path': str(document), 'discard': True})
        self.assertTrue(result.get('ok'), result)
        return document

    def _save_as(self, path):
        with patch('application.editor_service.pick_save_json_file', return_value=path):
            return self.editor._command_save({}, save_as=True)

    def test_save_as_copies_only_references_then_survives_removing_old_directory(self):
        document = self._open(self._project(component_image=True))
        images = document.parent / 'images'
        (images / 'nested').mkdir(parents=True)
        (images / 'scene.png').write_bytes(b'original static image bytes')
        (images / 'nested' / 'status.gif').write_bytes(b'original animation bytes')
        (images / 'private.jpg').write_bytes(b'unrelated')
        old_json = document.read_bytes()
        destination = self.root / '移交 副本' / '项目.json'
        old_token = self.editor._resources.token
        saved = self._save_as(destination)
        self.assertTrue(saved['ok'], saved)
        self.assertNotEqual(self.editor._resources.token, old_token)
        self.assertEqual(document.read_bytes(), old_json)
        document.parent.rename(self.root / '原工程已移走')
        self.assertTrue(self.editor._command_open_file({'path': str(destination)})['ok'])
        self.assertEqual(self.editor._resources.resolve('scene.png').read_bytes(), b'original static image bytes')
        self.assertEqual(self.editor._resources.resolve('nested/status.gif').read_bytes(), b'original animation bytes')
        self.assertFalse((destination.parent / 'images/private.jpg').exists())
        self.assertEqual(set(ref for _, _, ref in iter_asset_refs(json.loads(destination.read_bytes()))), {'scene.png', 'nested/status.gif'})

    def test_cancel_collision_and_missing_component_keep_original_path_and_output(self):
        document = self._open(self._project(component_image=True))
        images = document.parent / 'images'
        (images / 'nested').mkdir(parents=True)
        (images / 'scene.png').write_bytes(b'source')
        original = (self.editor._document_path, self.editor._resources.token, document.read_bytes())
        destination = self.root / 'target' / 'new.json'
        self.assertTrue(self._save_as(None)['cancelled'])
        missing = self._save_as(destination)
        self.assertFalse(missing['ok'])
        self.assertIn('indicator', missing['error'])
        self.assertIn('status.gif', missing['error'])
        self.assertFalse(destination.exists())
        (images / 'nested/status.gif').write_bytes(b'animation')
        clash = destination.parent / 'images/scene.png'
        clash.parent.mkdir(parents=True)
        clash.write_bytes(b'third-party asset')
        destination.write_bytes(b'already present')
        blocked = self._save_as(destination)
        self.assertTrue(blocked.get('asset_conflict'), blocked)
        self.assertEqual(destination.read_bytes(), b'already present')
        self.assertEqual(clash.read_bytes(), b'third-party asset')
        self.assertFalse((destination.parent / 'images/nested/status.gif').exists())
        self.assertEqual(original, (self.editor._document_path, self.editor._resources.token, document.read_bytes()))

    def test_first_save_after_recovery_preserves_unsaved_import_bytes(self):
        self.editor._import_image({'filename': '导入图.png', 'data': b'unsaved original'})
        ref, = [name for _, _, name in iter_asset_refs(self.editor._document.spec)]
        source = self.editor._resources.resolve(ref)
        self.assertTrue(source.is_relative_to(self.editor._recovery.session_dir))
        self.assertFalse((self.shared / ref).exists())
        self.assertTrue(self.editor._recovery.flush_now())
        old_session = self.editor._recovery.session_id
        with patch('application.editor_service.RecoveryStore', side_effect=lambda: RecoveryStore(root=self.recovery)):
            recovered = EditorService()
        self.addCleanup(recovered.shutdown_lifecycle)
        result = recovered._command_restore_recovery({'session_id': old_session})
        self.assertTrue(result['ok'], result)
        self.assertEqual(recovered._resources.resolve(ref).read_bytes(), b'unsaved original')
        destination = self.root / '首次保存' / 'doc.json'
        with patch('application.editor_service.pick_save_json_file', return_value=destination):
            saved = recovered._command_save({}, save_as=False)
        self.assertTrue(saved['ok'], saved)
        self.assertEqual((destination.parent / 'images' / ref).read_bytes(), b'unsaved original')
        self.assertIn(ref, [name for _, _, name in iter_asset_refs(json.loads(destination.read_bytes()))])

    def test_open_window_owns_its_draft_and_images_until_shutdown(self):
        self.editor.configure_launch_mode('desktop')
        self.editor._import_image({'filename': 'active.png', 'data': b'only active original'})
        owner = self.editor._recovery
        self.assertTrue(owner.flush_now())
        with patch('application.editor_service.RecoveryStore', side_effect=lambda: RecoveryStore(root=self.recovery)):
            peer = EditorService()
        self.addCleanup(peer.shutdown_lifecycle)
        peer.configure_launch_mode('desktop')
        payload = {'session_id': owner.session_id}
        self.assertEqual(peer._recovery.list_recoverable_sessions(), [])
        self.assertFalse(peer._command_restore_recovery(payload)['ok'])
        self.assertFalse(peer._command_discard_recovery(payload)['ok'])
        peer._recovery.ignore_sessions([owner.session_id])
        self.assertFalse((owner.session_dir / 'ignored').exists())
        self.assertEqual(self.editor._resources.resolve('active.png').read_bytes(), b'only active original')
        self.editor.shutdown_lifecycle()  # Dirty exit, not an explicit discard.
        self.assertEqual([s['session_id'] for s in peer._recovery.list_recoverable_sessions()], [owner.session_id])
        self.assertTrue(peer._command_restore_recovery(payload)['recovery_persisted'])
        self.assertEqual(peer._resources.resolve('active.png').read_bytes(), b'only active original')

    def test_failed_draft_handoff_preserves_source_session_and_retries_without_an_edit(self):
        self.editor._import_image({'filename': 'unsaved.png', 'data': b'only original'})
        old = self.editor._recovery
        self.assertTrue(old.flush_now())
        draft = old.load_draft(old.session_id)
        source_image = old.asset_workspace(draft.asset_workspace) / 'unsaved.png'
        with patch('application.editor_service.RecoveryStore', side_effect=lambda: RecoveryStore(root=self.recovery)):
            recovered = EditorService()
        self.addCleanup(recovered.shutdown_lifecycle)
        with patch.object(recovered._recovery, '_write_payload', side_effect=PermissionError('locked')):
            result = recovered._command_restore_recovery({'session_id': old.session_id})
        self.assertFalse(result['recovery_persisted'])
        self.assertTrue((old.session_dir / 'draft.json').is_file())
        self.assertEqual(source_image.read_bytes(), b'only original')
        self.assertTrue(recovered._recovery.flush_now())
        persisted = recovered._recovery.load_draft(recovered._recovery.session_id)
        self.assertEqual(persisted.document, recovered._document.spec)
        self.assertEqual((recovered._recovery.asset_workspace(persisted.asset_workspace) / 'unsaved.png').read_bytes(), b'only original')

    def test_confirming_after_switch_cannot_migrate_into_the_new_project(self):
        (self.shared / 'scene.png').write_bytes(b'only legacy')
        self._open(self._project())
        state = self.editor.ui_state(include_scene=False, include_analysis=True, lean=False)
        row, = state['legacy_assets']
        payload = {'token': state['asset_context_token'], 'base_revision': state['revision'], 'confirmed': [row]}
        other = self.root / 'second' / 'second.json'
        other.parent.mkdir()
        other.write_text(json.dumps(self._project()), encoding='utf-8')
        self.assertTrue(self.editor._command_open_file({'path': str(other), 'discard': True})['ok'])
        result = self.editor._migrate_legacy_assets(payload)
        self.assertFalse(result['ok'])
        self.assertFalse((other.parent / 'images/scene.png').exists())
