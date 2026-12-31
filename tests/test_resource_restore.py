import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from app.logic.video_replacer import VideoReplacer
from app.logic.font_replacer import FontReplacer
from app.logic.sound_replacer import SoundReplacer
from app.logic.personalization_restore import restore_personalization


class ResourceRestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.lib = Path(self.temp.name)
        self.game = self.lib / 'steamapps/common/Counter-Strike Global Offensive'
        self.videos = self.game / 'game/csgo/panorama/videos'
        self.fonts = self.game / 'game/csgo/panorama/fonts'
        self.global_conf = self.game / 'game/core/panorama/fonts/conf.d/42-repl-global.conf'
        self.cfg = self.game / 'game/csgo/cfg'
        for folder in (self.videos, self.fonts, self.global_conf.parent, self.cfg):
            folder.mkdir(parents=True, exist_ok=True)
        self.video = VideoReplacer(str(self.lib))
        self.font = FontReplacer(str(self.lib))
        self.sound = SoundReplacer(str(self.game))
        self.clip = self.lib / 'custom.webm'
        self.clip.write_bytes(b'custom video')
        self.ttf = self.lib / 'custom.ttf'
        self.ttf.write_bytes(b'custom font')
        self.audio = self.lib / 'custom.vsnd_c'
        self.audio.write_bytes(b'custom audio')

    def test_selected_restore_retains_presets_and_unselected_items(self):
        (self.videos/'linemap.webm').write_bytes(b'original')
        (self.videos/'intro.webm').write_bytes(b'intro')
        self.assertTrue(self.video.replace_start_button(str(self.clip))['success'])
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.assertTrue(self.sound.replace_sound(str(self.audio))['success'])
        self.assertTrue(self.font.replace_font(str(self.ttf))['success'])
        config = dict(current_video='clip', current_font_path=str(self.ttf), current_font='custom',
                      font_ui_scale=1.25, font_presets=['keep'], current_sound='sound')
        results = restore_personalization(self.game, config, ['font', 'start_button'])
        self.assertEqual([v[0] for v in results.values()], ['restored', 'restored'])
        self.assertEqual((self.videos/'linemap.webm').read_bytes(), b'original')
        self.assertNotEqual((self.videos/'intro.webm').read_bytes(), b'intro')
        self.assertEqual(config['current_video'], 'clip')
        self.assertFalse(config.get('current_font_path'))
        self.assertFalse(config.get('current_font'))
        self.assertEqual(config['font_ui_scale'], 1)
        self.assertEqual(config['font_presets'], ['keep'])
        results = restore_personalization(self.game, config, ['video', 'sound'])
        self.assertEqual([v[0] for v in results.values()], ['restored', 'restored'])
        self.assertEqual((self.videos/'intro.webm').read_bytes(), b'intro')

    def test_legacy_font_without_backup_quarantines_only_known_files(self):
        self.assertTrue(self.font.replace_font(str(self.ttf), ui_scale=1.25)['success'])
        root = self.game/'.cs2toolkit-resource-backups/font'
        (root/'active.json').unlink()
        (self.fonts/'keep.ttf').write_bytes(b'unrelated')
        config = dict(current_font_path=str(self.ttf))
        result = restore_personalization(self.game, config, ['font'])
        self.assertEqual(result['font'][0], 'verify')
        self.assertFalse(config.get('current_font_path'))
        self.assertFalse((self.fonts/'fonts.conf').exists())
        self.assertFalse(self.global_conf.exists())
        self.assertFalse((self.fonts/'custom.ttf').exists())
        self.assertEqual(next(root.glob('legacy-*/custom.ttf')).read_bytes(), self.ttf.read_bytes())
        self.assertEqual((self.fonts/'keep.ttf').read_bytes(), b'unrelated')

    def test_verified_game_retains_unknown_files_and_moves_matching_old_font_copy(self):
        source = self.lib/'原字体.ttf'
        source.write_bytes(b'font contents')
        (self.fonts/source.name).write_bytes(source.read_bytes())
        (self.fonts/'cs2toolkit.ttf').write_bytes(b'unrelated')
        (self.fonts/'fonts.conf').write_bytes(b'restored by Steam')
        result = restore_personalization(self.game, dict(current_font_path=str(source)), ['font'])
        self.assertEqual(result['font'][0], 'verify')
        self.assertTrue(source.exists())
        self.assertFalse((self.fonts/source.name).exists())
        self.assertEqual((self.fonts/'cs2toolkit.ttf').read_bytes(), b'unrelated')
        self.assertEqual((self.fonts/'fonts.conf').read_bytes(), b'restored by Steam')

    def test_backup_containing_previous_tool_config_is_not_official(self):
        self.assertTrue(self.font.replace_font(str(self.ttf))['success'])
        (self.game/'.cs2toolkit-resource-backups/font/active.json').unlink()
        another = self.lib/'second.ttf'
        another.write_bytes(b'new font')
        self.assertTrue(self.font.replace_font(str(another))['success'])
        self.assertEqual(restore_personalization(self.game, {}, ['font'])['font'][0], 'verify')
        self.assertFalse(self.global_conf.exists())
        self.assertFalse((self.fonts/'custom.ttf').exists())

    def test_invalid_backup_does_not_trigger_legacy_cleanup_or_block_other_items(self):
        self.assertTrue(self.font.replace_font(str(self.ttf))['success'])
        (self.game/'.cs2toolkit-resource-backups/font/active.json').write_text('broken')
        self.assertTrue(self.sound.replace_sound(str(self.audio))['success'])
        config = dict(current_font_path=str(self.ttf), current_video='intro')
        result = restore_personalization(self.game, config, ['font', 'sound', 'video'])
        self.assertEqual(result['font'][0], 'failed')
        self.assertEqual(result['video'][0], 'verify')
        self.assertEqual(result['sound'][0], 'restored')
        self.assertTrue(config['current_font_path'])
        self.assertTrue(self.global_conf.exists())

    def test_legacy_restore_preserves_unrecognized_configs_and_unrelated_cache(self):
        from app.logic.font_config import FontConfigManager
        conf = self.fonts/'fonts.conf'
        conf.write_text(FontConfigManager.generate_fonts_conf('x', '../keep.ttf'), encoding='utf8')
        self.global_conf.write_bytes(b'user')
        outside = self.fonts.parent/'keep.ttf'
        outside.write_bytes(b'user font')
        cache = self.lib/'fontconfig/cache'
        cache.mkdir(parents=True)
        other = cache/('a'*32+'-le64.cache-7')
        ours = cache/('b'*32+'-le64.cache-7')
        other.write_bytes(b'\0C:/Windows/Fonts\0')
        ours.write_bytes(b'\0'+self.fonts.as_posix().encode()+b'\0')
        with patch.dict('os.environ', TEMP=str(self.lib)):
            restore_personalization(self.game, {}, ['font'])
        self.assertTrue(conf.exists())
        self.assertEqual(self.global_conf.read_bytes(), b'user')
        self.assertTrue(outside.exists())
        self.assertTrue(other.exists())
        self.assertFalse(ours.exists())

    def test_repeated_video_replacement_restores_first_original_and_only_changed_files(self):
        for name in self.video.get_target_filenames('both'):
            (self.videos/name).write_bytes(name.encode())
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.clip.write_bytes(b'second')
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.assertTrue(VideoReplacer(str(self.lib)).restore_video()['success'])
        for name in self.video.get_target_filenames('both'):
            self.assertEqual((self.videos/name).read_bytes(), name.encode())

    def test_missing_video_backup_never_deletes_current_files(self):
        target = self.videos/'intro.webm'
        target.write_bytes(b'only remaining copy')
        self.assertFalse(self.video.restore_video()['success'])
        self.assertEqual(target.read_bytes(), b'only remaining copy')

    def test_font_preserves_other_files_and_restores_overwritten_font_and_configs(self):
        originals = {self.fonts/'valve.ttf': b'valve', self.fonts/'custom.ttf': b'original collision',
                     self.fonts/'fonts.conf': b'original config', self.global_conf: b'global original'}
        for path, content in originals.items():
            path.write_bytes(content)
        self.assertTrue(self.font.replace_font(str(self.ttf))['success'])
        self.assertEqual((self.fonts/'valve.ttf').read_bytes(), b'valve')
        another = self.lib/'another.ttf'
        another.write_bytes(b'next font')
        self.assertTrue(self.font.replace_font(str(another))['success'])
        self.assertTrue(FontReplacer(str(self.lib)).restore_font()['success'])
        for path, content in originals.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertFalse((self.fonts/'another.ttf').exists())

    def test_missing_font_backup_leaves_game_resources_intact(self):
        self.global_conf.write_bytes(b'original')
        (self.fonts/'valve.ttf').write_bytes(b'original font')
        self.assertFalse(self.font.restore_font()['success'])
        self.assertEqual(self.global_conf.read_bytes(), b'original')
        self.assertEqual((self.fonts/'valve.ttf').read_bytes(), b'original font')

    def test_sound_restores_exact_config_bytes_and_only_its_audio(self):
        autoexec = self.cfg/'autoexec.cfg'
        original = b'// user config\r\nexec options\r\nbind x y\r\n'
        autoexec.write_bytes(original)
        (self.cfg/'op.cfg').write_bytes(b'user op')
        custom = self.game/'game/csgo/sounds/customsounds'
        custom.mkdir(parents=True)
        (custom/self.audio.name).write_bytes(b'original audio')
        (custom/'unrelated.vsnd_c').write_bytes(b'unrelated')
        self.assertTrue(self.sound.replace_sound(str(self.audio))['success'])
        self.assertTrue(SoundReplacer(str(self.game)).restore_sound()['success'])
        self.assertEqual(autoexec.read_bytes(), original)
        self.assertEqual((self.cfg/'op.cfg').read_bytes(), b'user op')
        self.assertEqual((custom/self.audio.name).read_bytes(), b'original audio')
        self.assertEqual((custom/'unrelated.vsnd_c').read_bytes(), b'unrelated')

    def test_font_failure_rolls_back_partial_changes(self):
        (self.fonts/'fonts.conf').write_bytes(b'original config')
        self.global_conf.write_bytes(b'global original')
        with patch.object(self.font, 'update_global_conf', side_effect=OSError('locked')):
            self.assertFalse(self.font.replace_font(str(self.ttf))['success'])
        self.assertEqual((self.fonts/'fonts.conf').read_bytes(), b'original config')
        self.assertEqual(self.global_conf.read_bytes(), b'global original')
        self.assertFalse((self.fonts/self.ttf.name).exists())

    def test_corrupt_backup_fails_before_restoring_any_file(self):
        for name in self.video.get_target_filenames('intl'):
            (self.videos/name).write_bytes(b'original')
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        backups = list(self.game.rglob('*intro720p.webm'))
        backups = [p for p in backups if self.videos not in p.parents]
        self.assertTrue(backups, 'Replacement must persist original game files')
        backups[0].write_bytes(b'corrupt backup')
        self.assertFalse(self.video.restore_video()['success'])
        for name in self.video.get_target_filenames('intl'):
            self.assertEqual((self.videos/name).read_bytes(), b'custom video')

    def test_new_files_are_removed_and_a_later_replacement_uses_new_originals(self):
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.assertTrue(self.video.restore_video()['success'])
        self.assertFalse((self.videos/'intro.webm').exists())
        (self.videos/'intro.webm').write_bytes(b'game updated original')
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.assertTrue(self.video.restore_video()['success'])
        self.assertEqual((self.videos/'intro.webm').read_bytes(), b'game updated original')

    def test_video_failure_restores_previous_working_replacement(self):
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.clip.write_bytes(b'next')
        import shutil
        real_copy = shutil.copy2
        def fail_second(src, dst, *args, **kwargs):
            if Path(dst) == self.videos/'intro720p.webm':
                raise PermissionError('locked')
            return real_copy(src, dst, *args, **kwargs)
        with patch('app.logic.video_replacer.shutil.copy2', side_effect=fail_second):
            self.assertFalse(self.video.replace_video(str(self.clip), 'intl')['success'])
        for name in self.video.get_target_filenames('intl'):
            self.assertEqual((self.videos/name).read_bytes(), b'custom video')
        self.assertTrue(self.video.restore_video()['success'])
        self.assertFalse((self.videos/'intro.webm').exists())

    def test_backup_failure_prevents_game_writes(self):
        (self.videos/'intro.webm').write_bytes(b'original')
        with patch('app.logic.replacement_backup.ReplacementBackup.commit', side_effect=OSError('disk full')):
            self.assertFalse(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.assertEqual((self.videos/'intro.webm').read_bytes(), b'original')
        self.assertFalse((self.videos/'intro720p.webm').exists())

    def test_reset_reports_legacy_missing_backup_and_preserves_files(self):
        from app.logic.resource_originals import restore_game_resources
        (self.videos/'intro.webm').write_bytes(b'legacy video')
        errors = restore_game_resources(self.game, {'current_video': 'legacy'})
        self.assertEqual(len(errors), 1)
        self.assertEqual((self.videos/'intro.webm').read_bytes(), b'legacy video')

    def test_reset_restores_backup_even_when_configuration_was_lost(self):
        from app.logic.resource_originals import restore_game_resources
        (self.videos/'intro.webm').write_bytes(b'original')
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.assertEqual(restore_game_resources(self.game, {}), [])
        self.assertEqual((self.videos/'intro.webm').read_bytes(), b'original')

    def test_reset_failure_does_not_announce_success_or_clear_settings(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from app.ui.pages.setting_page import SettingPage
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        app = QApplication.instance() or QApplication([])
        config = MagicMock()
        config.get.side_effect = lambda key, default=None: {'current_video':'legacy'}.get(key,default)
        parent = MagicMock()
        parent.steam_path = str(self.game)
        page = SimpleNamespace(parent_window=parent, config_manager=config, themeCard=MagicMock(), _on_theme_changed=MagicMock())
        prefix = 'app.ui.pages.setting_page.'
        with patch(prefix+'MessageBoxBase') as dialog, patch(prefix+'SubtitleLabel'), patch(prefix+'BodyLabel'):
            dialog.return_value.exec.return_value = True
            SettingPage._on_reset_all(page)
        config.reset_all.assert_not_called()
        parent.show_success.assert_not_called()
        parent.show_error.assert_called_once()

    def test_manual_sound_restore_clears_selection_for_later_reset(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from app.main_window import CS2Tool
        from unittest.mock import MagicMock
        config = {'current_sound': 'custom', 'current_sound_path': str(self.audio)}
        self.assertTrue(self.sound.replace_sound(str(self.audio))['success'])
        window = MagicMock()
        window.steam_path = str(self.game)
        window.config_manager.set.side_effect = lambda key, value: config.update({key: value})
        CS2Tool.restore_sound(window)
        self.assertFalse(config['current_sound'])
        self.assertFalse(config['current_sound_path'])
        from app.logic.resource_originals import restore_game_resources
        self.assertEqual(restore_game_resources(self.game, config), [])

    def test_failed_rollback_retains_previous_custom_files_and_manifest(self):
        from app.logic.resource_originals import ResourceOriginals
        from app.logic.replacement_backup import ReplacementBackup
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        manager = ResourceOriginals(self.game, 'video')
        target = self.videos/'intro.webm'
        with patch.object(ReplacementBackup, 'restore', side_effect=PermissionError('still locked')):
            with self.assertRaises(Exception):
                with manager.replacing([target]):
                    target.write_bytes(b'partial')
                    raise OSError('failed write')
        manifests = list(manager.root.glob('transaction-*/rollback-*/manifest.json'))
        self.assertTrue(manifests, 'Do not discard rollback data when restoration itself fails')
        saved = ReplacementBackup.from_manifest(manifests[0])
        entry = next(iter(saved._entries.values()))
        self.assertEqual(saved._backup_file_path(entry['backup_path']).read_bytes(), b'custom video')

    def test_partial_reset_can_be_retried_after_a_resource_is_restored(self):
        from app.logic.resource_originals import restore_game_resources
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        self.assertTrue(self.font.replace_font(str(self.ttf))['success'])
        config = {'current_video':'custom', 'current_font':'custom'}
        with patch.object(FontReplacer, 'restore_font', return_value={'success':False,'error':'locked'}):
            self.assertEqual(len(restore_game_resources(self.game, config)), 1)
        self.assertFalse(config.get('current_video'))
        self.assertEqual(restore_game_resources(self.game, config), [])

    def test_case_variant_font_name_restores_one_original_on_windows(self):
        import os
        if os.name != 'nt':
            self.skipTest('Windows path equivalence')
        (self.fonts/'custom.ttf').write_bytes(b'original font')
        upper = self.lib/'upper/Custom.ttf'
        upper.parent.mkdir()
        upper.write_bytes(b'first custom')
        self.assertTrue(self.font.replace_font(str(upper))['success'])
        self.assertTrue(self.font.replace_font(str(self.ttf))['success'])
        self.assertTrue(self.font.restore_font()['success'])
        self.assertEqual((self.fonts/'custom.ttf').read_bytes(), b'original font')

    def test_damaged_manifest_does_not_treat_unknown_existence_as_absence(self):
        import json
        self.assertTrue(self.video.replace_video(str(self.clip), 'intl')['success'])
        manifest = next(self.game.glob('.cs2toolkit-resource-backups/video/originals-*/manifest.json'))
        doc = json.loads(manifest.read_text(encoding='utf-8'))
        del doc['files'][0]['existed']
        manifest.write_text(json.dumps(doc), encoding='utf-8')
        self.assertFalse(self.video.restore_video()['success'])
        self.assertEqual((self.videos/'intro.webm').read_bytes(), b'custom video')
