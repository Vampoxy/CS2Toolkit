import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QWidget

from app.logic.config_manager import ConfigManager
from app.ui.pages.customize_page import CustomizePage, RestoreDialog

APP = QApplication.instance() or QApplication([])


class PersonalizationMenuTests(unittest.TestCase):
    def setUp(self):
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.window.resize(750, 730)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        game = Path(temp.name)
        (game/'game/csgo').mkdir(parents=True)
        self.window.steam_path = str(game)
        config = self.window.config_manager = ConfigManager.__new__(ConfigManager)
        config.presets_file = str(game/'preconfig.json')
        config.config = dict(current_font='test', current_font_path='old.ttf', font_ui_scale=1.4,
                             current_video='custom.webm', font_presets=['keep'])
        for name in ('browse_font_file execute_font_replace save_font_preset apply_font_preset_from_item '
                     'browse_video execute_replace save_preset apply_preset_from_item browse_sound_file '
                     'execute_sound_replace restore_sound open_sound_tutorial save_sound_preset '
                     'apply_sound_preset_from_item update_home_status update_font_info update_sound_info').split():
            setattr(self.window, name, Mock())
        self.page = CustomizePage(self.window)
        self.page.resize(660, 660)
        self.page._message = Mock()

    def test_no_default_selection_and_select_all(self):
        dialog = RestoreDialog(self.window)
        self.assertFalse(dialog.yesButton.isEnabled())
        dialog.select_all.click()
        self.assertEqual(dialog.selected(), ['video', 'start_button', 'sound', 'font'])
        dialog.select_all.click()
        self.assertFalse(dialog.yesButton.isEnabled())
        dialog.checks['video'].click()
        self.assertEqual(dialog.selected(), ['video'])
        self.assertTrue(dialog.yesButton.isEnabled())

    @patch('app.ui.pages.customize_page.LaunchManager.is_cs2_running', return_value=False)
    def test_font_only_persists_unbinding_without_resetting_other_items(self, running):
        def confirm(dialog):
            self.assertEqual(dialog.selected(), ['font'])
            return 1
        with patch.object(RestoreDialog, 'exec', confirm):
            self.page.font_page.restore_font_btn.click()
        saved = json.loads(Path(self.window.config_manager.presets_file).read_bytes())
        self.assertFalse(saved['current_font_path'])
        self.assertEqual(saved['font_presets'], ['keep'])
        self.assertEqual(saved['current_video'], 'custom.webm')
        self.assertEqual(self.page.font_page.scale_slider.value(), 100)
        self.assertIn('Steam', self.page._message.call_args.args[1])

    @patch('app.ui.pages.customize_page.restore_personalization')
    def test_cancel_or_running_game_never_writes(self, restore):
        with patch.object(RestoreDialog, 'exec', return_value=0):
            self.page.restore_btn.click()
        with patch.object(RestoreDialog, 'exec', return_value=1), patch(
                'app.ui.pages.customize_page.LaunchManager.is_cs2_running', return_value=True):
            self.page.font_page.restore_font_btn.click()
        restore.assert_not_called()
        self.page._message.assert_called_once()
