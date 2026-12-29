import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from PySide6.QtWidgets import QApplication,QWidget
from tests.test_kill_feedback import packet

APP=QApplication.instance() or QApplication([])

class HeadshotAudioTests(unittest.TestCase):
    def test_event_editor_exposes_and_round_trips_global_headshot_sound(self):
        from app.ui.event_dialog import AddEventDialog
        from app.ui.components import REALTIME_EVENT_MAPPING
        parent=QWidget();parent.resize(900,800);dialog=AddEventDialog(parent)
        try:
            self.assertIn('headshot',REALTIME_EVENT_MAPPING.values())
            dialog.set_config({'event':'headshot','weapon':'全局事件','sound':'hs.wav','volume':65})
            config=dialog.get_config()
            self.assertEqual(config['event'],'headshot')
            self.assertEqual(config['weapon'],'全局事件')
            self.assertFalse(dialog.weapon_name_input.isHidden())
            self.assertEqual(dialog.weapon_name_input.currentText(), '所有枪械')
            self.assertFalse(dialog.advanced_checkbox.isHidden())
        finally:dialog.close();dialog.deleteLater();parent.deleteLater()

    def run_kills(self,has_clip=True):
        from app.ui.integrated_sound_page import IntegratedSoundPage
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        clip=Path(folder.name)/'hs.wav'
        if has_clip:clip.write_bytes(b'fixture')
        page=IntegratedSoundPage();page.config_manager=Mock(get=lambda key,default=None:default)
        page.sound_player=Mock();page._runtime_events=[{'event':'headshot','weapon':'全局事件',
            'sound':str(clip),'volume':65}]
        self.addCleanup(page.deleteLater);self.addCleanup(page.close);self.addCleanup(page._save_timer.stop)
        with patch('app.ui.integrated_sound_page.builtin_audio_override',return_value=('paired.wav',50)), \
             patch('app.ui.integrated_sound_page.builtin_audio_rate',return_value=1.):
            for value in (packet(),packet(),packet(1,1),packet(1,1)):
                page.process_game_state(value)
            calls=list(page.sound_player.play_sound.call_args_list)
            page.process_game_state(packet(2,1))
        return clip,calls,page.sound_player.play_sound.call_args_list

    def test_saved_event_row_keeps_headshot_type_and_shows_weapon_filter(self):
        from app.ui.components import EventConfigWidget
        widget=EventConfigWidget()
        try:
            widget.set_config({'event':'headshot','weapon':'全局事件','sound':'hs.wav','volume':65})
            saved=widget.get_config()
            self.assertEqual(saved['event'],'headshot')
            self.assertEqual(saved['weapon'],'全局事件')
            self.assertEqual(saved['sound'],'hs.wav')
            self.assertFalse(widget.weapon_name_input.isHidden())
            self.assertEqual(widget.weapon_name_input.currentText(), '所有枪械')
        finally:widget.deleteLater()

    def test_headshot_custom_sound_replaces_paired_kill_once_and_normal_keeps_paired_sound(self):
        clip,first,all_calls=self.run_kills()
        self.assertEqual(len(first),1)
        self.assertEqual(first[0].args,(str(clip),65))
        self.assertEqual(first[0].kwargs,{'channel':'kill'})
        self.assertEqual(len(all_calls),2)
        self.assertEqual(all_calls[1].args,('paired.wav',50))

    def test_missing_headshot_clip_falls_back_to_existing_paired_kill_sound(self):
        _,first,_=self.run_kills(False)
        self.assertEqual(len(first),1)
        self.assertEqual(first[0].args,('paired.wav',50))

    def test_legacy_sound_pack_does_not_double_play_when_custom_headshot_owns_event(self):
        from app.logic.gsi_sound_handler import GSISoundHandler
        with tempfile.TemporaryDirectory() as folder:
            clip=Path(folder)/'hs.wav';clip.write_bytes(b'fixture')
            events=[{'event':'headshot','sound':str(clip),'volume':50}]
            config=Mock(get=lambda key,default=None: events if key=='gsi_events' else
                {'kill_icon_scheme':'builtin','kill_icon_builtin':{'icon_id':'preset:crossfire'}} if key=='visual' else default)
            handler=GSISoundHandler(config);handler.sound_player=Mock();handler.last_game_state=packet()
            handler._check_kill_events(packet(1,1))
            handler.sound_player.play_sound.assert_not_called()

    def test_sparse_advanced_headshot_clips_and_disabled_events_fall_back_safely(self):
        from app.logic.kill_feedback import configured_headshot_sound
        with tempfile.TemporaryDirectory() as folder:
            clip=Path(folder)/'hs.wav';clip.write_bytes(b'fixture')
            event={'event':'headshot','is_advanced':True,'sounds_1_5':[None,{'path':str(clip),'volume':37}]}
            self.assertIsNone(configured_headshot_sound([event],1))
            self.assertEqual(configured_headshot_sound([event],2),(str(clip),37))
            self.assertEqual(configured_headshot_sound([event],20),(str(clip),37))
            event['enabled']=False
            self.assertIsNone(configured_headshot_sound([event],2))

    def test_weapon_headshot_round_trip_and_global_default(self):
        from app.ui.event_dialog import AddEventDialog
        from app.ui.components import EventConfigWidget
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        dialog, row = AddEventDialog(parent), EventConfigWidget(parent)
        dialog.event_type_combo.setCurrentIndex(7)
        self.assertEqual(dialog.weapon_name_input.currentText(), '所有枪械')
        weapons = [dialog.weapon_cn_to_en[name] for name in dialog.fire_weapon_names]
        for expected in ('weapon_tec9', 'weapon_fiveseven', 'weapon_m4a1', 'weapon_awp'):
            self.assertIn(expected, weapons)
        for weapon in weapons:
            if weapon == 'all_weapons':
                continue
            dialog.set_config(dict(event='headshot', weapon=weapon, is_advanced=True,
                                   master_volume=60, sounds_1_5=[dict(path=__file__, volume=70)]))
            row.set_config(dialog.get_config())
            saved = row.get_config()
            self.assertEqual(saved['weapon'], weapon)
            self.assertEqual(saved['master_volume'], 60)
            self.assertEqual(saved['sounds_1_5'][0]['volume'], 70)
        dialog.set_config(dict(event='headshot', sound=__file__))
        self.assertEqual(dialog.get_config()['weapon'], '全局事件')

    def test_legacy_pack_only_yields_to_a_matching_headshot(self):
        from app.logic.gsi_sound_handler import GSISoundHandler
        rule = dict(event='headshot', sound=__file__, weapon='weapon_tec9')
        config = Mock(get=lambda key, default=None: [rule] if key == 'gsi_events' else default)
        handler = GSISoundHandler(config)
        handler.last_game_state = packet()
        handler._play_sound = Mock()
        handler._check_kill_events(packet(1, 1))
        handler._play_sound.assert_called_once_with('weapon_kill')
        handler._play_sound.reset_mock()
        rule['weapon'] = 'weapon_ak47'
        handler._check_kill_events(packet(1, 1))
        handler._play_sound.assert_not_called()

    def test_specific_slot_precedes_global_without_stealing_other_guns(self):
        from app.logic.kill_feedback import configured_headshot_sound
        generic = dict(event='headshot', sound=__file__, volume=17)
        specific = dict(event='headshot', weapon='weapon_p2000', is_advanced=True, master_volume=50,
                        sounds_1_5=[{}, dict(path=__file__, volume=70)])
        events = [generic, specific]
        self.assertEqual(configured_headshot_sound(events, 2, 'weapon_hkp2000'), (__file__, 35))
        self.assertEqual(configured_headshot_sound(events, 1, 'weapon_hkp2000'), (__file__, 17))
        self.assertIsNone(configured_headshot_sound([specific], 2, 'weapon_tec9'))
        self.assertIsNone(configured_headshot_sound([specific], 2))
        for broken in (dict(specific, enabled=False), dict(specific, sounds_1_5=[dict(path='bad.wav')])):
            self.assertEqual(configured_headshot_sound([broken, generic], 2, 'weapon_p2000'), (__file__, 17))

    def test_shot_with_switch_live_and_deciding_kill(self):
        from app.ui.integrated_sound_page import IntegratedSoundPage
        for phase in ('live', 'over'):
            page = IntegratedSoundPage()
            self.addCleanup(page.deleteLater)
            self.addCleanup(page._audio_timeout.stop)
            page.sound_player = Mock()
            page._runtime_events = [dict(event='headshot', sound=__file__, volume=20),
                                    dict(event='headshot', weapon='weapon_ak47', sound=__file__, volume=45),
                                    dict(event='headshot', weapon='weapon_m4a1', sound=__file__, volume=75)]
            before, after = packet(), packet(1, 1)
            before['player']['weapons']['weapon_0']['ammo_clip'] = 30
            after['player']['weapons']['weapon_0'].update(ammo_clip=29, state='holstered')
            after['player']['weapons']['weapon_1'] = dict(name='weapon_m4a1', state='active')
            after['round']['phase'] = phase
            for sample in (before, after, after):
                page.process_game_state(sample)
            page.sound_player.play_sound.assert_called_once_with(__file__, 45, channel='kill')

    def test_other_gun_falls_back_to_normal_weapon_kill(self):
        from app.ui.integrated_sound_page import IntegratedSoundPage
        page = IntegratedSoundPage()
        self.addCleanup(page.deleteLater)
        page.sound_player = Mock()
        page._runtime_events = [dict(event='headshot', weapon='weapon_tec9', sound=__file__, volume=15),
                                dict(event='weapon_kill', weapon='weapon_ak47', sound=__file__, volume=50)]
        for data in (packet(), packet(1, 1), packet(2, 1)):
            page.process_game_state(data)
        self.assertEqual([c.args[1] for c in page.sound_player.play_sound.call_args_list], [50, 50])
