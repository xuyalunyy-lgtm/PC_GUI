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

    def test_picked_video_from_blank_project_survives_save_as_and_reopen(self):
        from codegen.c_support import c_utf8_string
        from infrastructure.simulator_video import interlude_dispatch

        original = self.root / '测试.mp4'
        original.write_bytes(b'original video bytes')
        with patch('application.editor_service.pick_open_file', return_value=original) as picker:
            self.assertTrue(self.editor._import_video({})['ok'])
            picker.assert_called_once()
        spec = self.editor.read_spec()
        self.assertEqual(spec['lvgl_version'], '9')
        video, = spec['pages'][0]['widgets']
        self.assertEqual((video['type'], video['native_mp4']), ('container', 'videos/测试.mp4'))
        self.assertIn('ui_router_page_main(router)->video', interlude_dispatch(spec, self.editor._resources.project_dir, 2))
        with self.assertRaisesRegex(ValueError, '每页只能'):
            self.editor._import_video({})
        self.editor._undo_edit()
        self.assertEqual(self.editor.read_spec()['lvgl_version'], '9')
        self.assertFalse(self.editor.read_spec()['pages'][0]['widgets'])
        self.editor._redo_edit()
        first = self.root / '工程' / 'project.json'
        second = self.root / '副本' / 'project.json'
        original.unlink()
        for path in (first, second):
            self.assertTrue(self._save_as(path)['ok'])
            self.assertEqual((path.parent / video['native_mp4']).read_bytes(), b'original video bytes')
        first.parent.rename(self.root / 'moved')
        self.assertTrue(self.editor._command_open_file({'path': str(second)})['ok'])
        expected = c_utf8_string((second.parent / video['native_mp4']).as_posix())
        self.assertIn(expected, interlude_dispatch(self.editor.read_spec(), self.editor._resources.project_dir, 2))

    def test_video_placement_uses_resolved_nested_container_dimensions(self):
        project = empty_project()
        project['screen'].update(width=480, height=240)
        project['pages'][0]['widgets'] = [
            {'id': 'outer', 'type': 'container', 'width': '75%', 'height': '100%'},
            {'id': 'inner', 'type': 'container', 'parent': 'outer', 'width': '50%', 'height': 'content'},
        ]
        self._open(project)
        self.editor.selected_widget = 'inner'
        self.editor.selected_ids = ['inner']
        clip = self.root / 'clip.mp4'
        clip.write_bytes(b'video')
        with patch('application.editor_service.pick_open_file', return_value=clip):
            self.assertTrue(self.editor._import_video({})['ok'])
        outer, inner, video = self.editor.read_spec()['pages'][0]['widgets']
        self.assertEqual((outer['width'], inner['width'], inner['height']), ('75%', '50%', 'content'))
        # The resolved 180 x 80 parent fits a 142 x 79 video.
        self.assertEqual((video['parent'], video['x'], video['y'], video['width'], video['height']),
                         ('inner', 19, 0, 142, 79))

    def test_legacy_v8_import_keeps_its_sdk_and_uses_the_v8_native_generator(self):
        from domain.generation import resolve_generation_target

        project = empty_project()
        project['lvgl_version'] = '8'
        self._open(project)
        movie = self.root / 'clip.mp4'
        movie.write_bytes(b'v8 clip')
        with patch('application.editor_service.pick_open_file', return_value=movie):
            self.assertTrue(self.editor._import_video({})['ok'])
        spec = self.editor.read_spec()
        self.assertEqual(spec['lvgl_release'], '8.4.0')
        self.assertEqual(resolve_generation_target(spec), 2)

    def test_recovered_unpinned_v8_changes_generator_only_after_choosing_a_video(self):
        from domain.generation import resolve_generation_target

        draft = RecoveryStore(session_id='old-v8', root=self.recovery)
        draft.schedule(document={**empty_project(), 'lvgl_version': '8'}, current_page='main',
                       document_path=None, dsl_draft=None, dirty=True, saved_fingerprint=None)
        self.assertTrue(draft.flush_now())
        self.assertTrue(self.editor._command_restore_recovery({'session_id': draft.session_id})['ok'])
        before = self.editor.read_spec()
        self.assertNotIn('lvgl_release', before)
        self.assertEqual(resolve_generation_target(before), 1)
        with patch('application.editor_service.pick_open_file', return_value=None):
            self.assertTrue(self.editor._import_video({})['cancelled'])
        self.assertEqual(self.editor.read_spec(), before)

        clip = self.root / 'clip.mp4'
        clip.write_bytes(b'original v8 clip')
        with patch('application.editor_service.pick_open_file', return_value=clip):
            self.assertTrue(self.editor._import_video({})['ok'])
        project = self.editor.read_spec()
        self.assertEqual(project.get('lvgl_release'), '8.4.0')
        self.assertEqual(resolve_generation_target(project), 2)
        destination = self.root / 'transfer' / 'project.json'
        self.assertTrue(self._save_as(destination)['ok'])
        self.assertTrue(self.editor._command_open_file({'path': str(destination)})['ok'])
        reopened = self.editor.read_spec()
        self.assertEqual(reopened, project)
        video, = reopened['pages'][0]['widgets']
        self.assertEqual((destination.parent / video['native_mp4']).read_bytes(), clip.read_bytes())

    def test_cancel_or_replace_video_leaves_existing_file_and_geometry_intact(self):
        before = self.editor.read_spec()
        with patch('application.editor_service.pick_open_file', return_value=None):
            self.assertTrue(self.editor._import_video({})['cancelled'])
        self.assertEqual(self.editor.read_spec(), before)
        original = self.root / '片段.mp4'
        original.write_bytes(b'first')
        with patch('application.editor_service.pick_open_file', return_value=original):
            self.editor._import_video({})
            self.editor.apply_widget_patch({'x': 4, 'width': 230})
            video, = self.editor.read_spec()['pages'][0]['widgets']
            original.write_bytes(b'second')
            self.editor._import_video({'replace_id': video['id']})
        updated, = self.editor.read_spec()['pages'][0]['widgets']
        self.assertEqual({**updated, 'native_mp4': video['native_mp4']}, video)
        self.assertEqual((self.editor._resources.project_dir / video['native_mp4']).read_bytes(), b'first')
        self.assertEqual((self.editor._resources.project_dir / updated['native_mp4']).read_bytes(), b'second')
        target = self.root / '交付' / 'ui.json'
        clash = target.parent / updated['native_mp4']
        clash.parent.mkdir(parents=True)
        clash.write_bytes(b'different project')
        self.assertTrue(self._save_as(target)['asset_conflict'])
        self.assertFalse(target.exists())
        self.assertEqual(clash.read_bytes(), b'different project')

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
        movie = self.root / '恢复验证.mp4'
        movie.write_bytes(b'unsaved MP4')
        with patch('application.editor_service.pick_open_file', return_value=movie):
            self.editor._import_video({})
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
        self.assertEqual((recovered._resources.project_dir / 'videos/恢复验证.mp4').read_bytes(), b'unsaved MP4')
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
