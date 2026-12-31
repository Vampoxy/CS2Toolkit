import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from app.logic.config_manager import ConfigManager
from app.ui.integrated_sound_page import IntegratedSoundPage
from app.ui.pages.setting_page import ImportConfirmDialog, ExportConfigDialog

APP = QApplication.instance() or QApplication([])


class SharingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # Dispose embedded Qt editors before the next case starts its event loop.
        self.addCleanup(APP.sendPostedEvents, None, QEvent.DeferredDelete)
        root = Path(folder.name)
        self.zip = root / '分享.zip'
        self.cfg = cfg = ConfigManager.__new__(ConfigManager)
        cfg.work_dir = str(root)
        cfg.presets_file = str(root / 'profile.json')
        self.rules = []
        for i, kind in enumerate(('weapon_fire', 'headshot', 'awp_result')):
            path = root / f'{i}.wav'
            path.write_bytes(bytes([i]))
            self.rules.append(dict(weapon='weapon_awp', event=kind, sound=str(path), volume=80))
        self.rules[2]['miss_sound'] = self.rules[0]['sound']
        cfg.config = dict(gsi_events=self.rules, gsi_enabled=True, bg_path=self.rules[0]['sound'],
                          bg_scale=1, bg_blur=4, bg_bright=80, theme='Light', private='local')

    def test_selected_only_includes_referenced_clips_and_no_other_settings(self):
        ok, msg = self.cfg.export_config(self.zip, '音效', selections={'gsi':True}, events=self.rules[2:])
        self.assertTrue(ok, msg)
        with zipfile.ZipFile(self.zip) as z:
            data = json.loads(z.read('config.json'))
            self.assertEqual(set(data), {'gsi_events'})
            self.assertEqual(len(data['gsi_events']), 1)
            self.assertNotIn('resources/gsi/1.wav', z.namelist())
            self.assertEqual(z.read(data['gsi_events'][0]['miss_sound']), b'\0')
        self.assertEqual([k for k,v in self.cfg.get_importable_sections(self.zip).items() if v], ['gsi'])
        self.assertTrue(Path(self.rules[2]['miss_sound']).is_file())

    def test_bg_must_have_file_and_legacy_leftovers_do_not_overwrite_local(self):
        for value in ('', 'resources/bg/missing.png', self.rules[0]['sound']):
            with zipfile.ZipFile(self.zip, 'w') as z:
                z.writestr('config.json', json.dumps(dict(bg_path=value,bg_blur=77,theme='Dark')))
            self.assertFalse(self.cfg.get_importable_sections(self.zip)['bg'])
            self.assertTrue(self.cfg.import_config(self.zip)[0])
            self.assertEqual(self.cfg.config['bg_blur'],4)
            self.assertEqual(self.cfg.config['theme'],'Dark')
            self.assertNotIn('go_pet',self.cfg.config)
        self.assertTrue(self.cfg.export_config(self.zip,'背景',selections={'bg':True})[0])
        self.assertTrue(self.cfg.get_importable_sections(self.zip)['bg'])
        self.assertTrue(self.cfg.export_config(self.zip,'主题',selections={'theme':True})[0])
        with zipfile.ZipFile(self.zip) as z:
            self.assertFalse(any(k.startswith('bg_') for k in json.loads(z.read('config.json'))))

    def test_append_decisions_and_full_replace(self):
        self.assertTrue(self.cfg.export_config(self.zip,'事件',selections={'gsi':True})[0])
        local = [dict(self.rules[1],volume=30),dict(self.rules[1],weapon='weapon_ak47')]
        for mode, conflict, expected in [('append','skip',[30,80,80,80]),('append','replace',[80]*4),
                                         ('append','both',[30]+[80]*4),('overwrite','skip',[80]*3)]:
            self.cfg.config.update(gsi_events=list(local),gsi_enabled=False)
            self.assertEqual(self.cfg.event_conflicts(self.zip), 1)
            ok,msg = self.cfg.import_config(self.zip, {'gsi':True}, event_mode=mode, conflict=conflict)
            self.assertTrue(ok,msg)
            self.assertEqual([e['volume'] for e in self.cfg.config['gsi_events']],expected)
            self.assertEqual(self.cfg.config['gsi_enabled'],mode=='overwrite')
            self.assertTrue(Path(self.cfg.config['gsi_events'][-1]['miss_sound']).is_file())

    def test_click_export_and_reimport_advanced_sound_files_in_visual_order(self):
        root = self.zip.parent
        self.cfg.configs_dir = str(root)
        self.rules[1].update(is_advanced=True,master_volume=45,sounds_1_5=[
            dict(path=self.rules[0]['sound'],volume=55),dict(path=self.rules[1]['sound'], volume=75)])
        page = IntegratedSoundPage(config_manager=self.cfg)
        self.addCleanup(page.deleteLater)
        page.resize(700,450)
        page.show()
        APP.processEvents()
        for index in (2,1):
            row = page.event_list.itemWidget(page.event_list.item(index))
            QTest.mouseClick(row.selection_box, Qt.LeftButton)
        self.assertEqual(len(page.selected_events()),2)
        with patch('app.ui.integrated_sound_page.QFileDialog.getSaveFileName', return_value=(str(self.zip), '')):
            page.export_selected_btn.click()
        self.assertTrue(self.cfg.is_valid_config_zip(str(self.zip)))
        self.cfg.config['gsi_events'] = [self.rules[0]]
        ok,msg=self.cfg.import_config(self.zip, {'gsi':True}, event_mode='append')
        self.assertTrue(ok,msg)
        page.load_events()
        events=page._runtime_events
        self.assertEqual([r['event'] for r in events],['weapon_fire','headshot','awp_result'])
        self.assertEqual(events[1]['master_volume'],45)
        self.assertEqual([Path(s['path']).read_bytes() for s in events[1]['sounds_1_5']],[b'\0',b'\1'])
        self.assertEqual(Path(events[2]['miss_sound']).read_bytes(), b'\0')

    def test_batch_checks_survive_row_controls_and_accidental_clicks(self):
        page = IntegratedSoundPage(config_manager=self.cfg)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page._save_timer.stop)
        page.resize(750, 520)
        page.show()
        APP.processEvents()
        listing = page.event_list
        rows = [listing.itemWidget(listing.item(i)) for i in range(3)]
        for row in rows[:2]:
            QTest.mouseClick(row.selection_box, Qt.LeftButton)

        def assert_batch():
            self.assertEqual([e['event'] for e in page.selected_events()], ['weapon_fire', 'headshot'])
            self.assertEqual([row.selection_box.isChecked() for row in rows], [True, True, False])
            self.assertEqual(page.selection_label.text(), '已选 2 / 3')

        assert_batch()
        with patch.object(rows[0], '_play_test_sound') as play:
            QTest.mouseClick(rows[0].test_btn, Qt.LeftButton)
            play.assert_called_once()
        assert_batch()
        with patch.object(rows[2], 'on_edit') as edit:
            QTest.mouseClick(rows[2].edit_btn, Qt.LeftButton)
            edit.assert_called_once()
        assert_batch()
        QTest.mouseClick(rows[1].volume_slider, Qt.LeftButton)
        assert_batch()
        for row in rows:
            QTest.mouseClick(row, Qt.LeftButton, pos=QPoint(2, 2))
            assert_batch()
        QTest.mouseClick(listing.viewport(), Qt.LeftButton, pos=QPoint(10, listing.viewport().height()-5))
        assert_batch()
        QTest.mouseClick(rows[2].selection_box, Qt.LeftButton)
        self.assertEqual(len(page.selected_events()),3)
        QTest.mouseClick(rows[1].selection_box, Qt.LeftButton)
        self.assertEqual([e['event'] for e in page.selected_events()], ['weapon_fire', 'awp_result'])

    def test_explicit_range_and_control_clicks_still_change_the_batch(self):
        page = IntegratedSoundPage(config_manager=self.cfg)
        self.addCleanup(page.deleteLater)
        page.resize(750, 520)
        page.show()
        APP.processEvents()
        listing = page.event_list

        def click(index, modifiers=Qt.NoModifier):
            pos = listing.visualItemRect(listing.item(index)).center()
            QTest.mouseClick(listing.viewport(), Qt.LeftButton, modifiers, pos)

        click(0)
        click(2, Qt.ShiftModifier)
        self.assertEqual(len(page.selected_events()), 3)
        click(1, Qt.ControlModifier)
        self.assertEqual([e['event'] for e in page.selected_events()], ['weapon_fire', 'awp_result'])
        click(1)
        self.assertEqual([e['event'] for e in page.selected_events()], ['weapon_fire', 'awp_result'])
        page.select_all_btn.click()
        page.select_all_btn.click()
        self.assertFalse(page.selected_events())

    def test_event_dialog_and_row_checks(self):
        parent=QWidget()
        self.addCleanup(parent.deleteLater)
        popup=ImportConfirmDialog({}, {'gsi':True},parent, conflicts=1)
        self.assertTrue(popup.checkboxes['bg'].isHidden())
        self.assertEqual(popup.event_options(), dict(event_mode='append',conflict='skip'))
        popup.mode_combo.setCurrentIndex(1)
        self.assertEqual(popup.event_options()['event_mode'], 'overwrite')
        self.assertTrue(popup.conflict_combo.isHidden())
        export=ExportConfigDialog(parent, selected_count=2)
        self.assertTrue(export.selected_only.isChecked())
        page=IntegratedSoundPage(config_manager=self.cfg)
        self.addCleanup(page.deleteLater)
        page.resize(700,390)
        page.show()
        APP.processEvents()
        row=lambda i:page.event_list.itemWidget(page.event_list.item(i))
        row(2).selection_box.click()
        row(0).selection_box.click()
        self.assertEqual([e['event'] for e in page.selected_events()],['weapon_fire','awp_result'])
        self.assertTrue(page.export_selected_btn.isEnabled())
        page.select_all_btn.click()
        self.assertEqual(len(page.selected_events()),3)
        page.select_all_btn.click()
        self.assertEqual(page.selected_events(),[])
        for _ in range(7):
            page._append_event(self.rules[0])
        APP.processEvents()
        scroll=page.event_list.verticalScrollBar()
        self.assertGreater(scroll.maximum(),0)
        self.assertEqual(scroll.value(),scroll.maximum())
        scroll.setValue(scroll.maximum()//2)
        at=scroll.value()
        row(1).selection_box.click()
        row(2).selection_box.click()
        page.save_events()
        APP.processEvents()
        self.assertEqual(scroll.value(),at)
        with patch('app.ui.integrated_sound_page.MessageBox.exec',return_value=True):
            page.delete_selected_events()
        self.assertEqual(len(self.cfg.config['gsi_events']),8)
        self.assertFalse(page.export_selected_btn.isEnabled())
