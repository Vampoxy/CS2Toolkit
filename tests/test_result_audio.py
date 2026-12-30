import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch
import wave

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QWidget
from app.logic.sound_player import SoundPlayer
from app.ui.components import EventConfigWidget
from app.ui.event_dialog import AddEventDialog
from app.ui.integrated_sound_page import IntegratedSoundPage
from tests.test_kill_feedback import packet

APP = QApplication.instance() or QApplication([])


def pump(milliseconds):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def snapshot(ammo, kills=0, *, health=100, deaths=0, state='active', name='weapon_awp'):
    data = packet(kills)
    player = data['player']
    player['weapons']['weapon_0'].update(name=name, ammo_clip=ammo, state=state)
    player['state']['health'] = health
    player['match_stats']['deaths'] = deaths
    return data


class ResultAudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.kill, self.miss, self.death, self.normal = [
            str(Path(temp.name) / (name + '.wav')) for name in ('击杀', '未击杀', '死亡', '全局')]
        for path in (self.kill, self.miss, self.death, self.normal):
            Path(path).touch()
        self.page = IntegratedSoundPage()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page._result_audio.reset)
        self.page.sound_player = Mock()
        self.result = dict(event='awp_result', sound=self.kill, duration=.8, volume=70,
                           miss_sound=self.miss, miss_duration=.15, miss_volume=20)
        self.page._runtime_events = [self.result, dict(event='player_death', sound=self.death),
                                     dict(event='kill', sound=self.normal)]
        self.play = self.page.sound_player.play_sound
        self.send = self.page.process_game_state

    def test_fire_per_decrease_with_specific_weapon_priority(self):
        self.page._runtime_events = [
            dict(event='weapon_fire', weapon='all_weapons', sound=self.normal),
            dict(event='weapon_fire', weapon='weapon_ak47', sound=self.kill, volume=23),
            dict(event='weapon_fire', weapon='weapon_p2000', sound=self.death, volume=61),
            dict(event='weapon_fire', weapon='weapon_awp', sound=self.miss, enabled=False)]
        for name, clips in [('weapon_ak47', [30, 29, 29, 25, 30]),
                            ('weapon_hkp2000', [13, 12]), ('weapon_awp', [5, 4])]:
            for clip in clips:
                self.send(snapshot(clip, name=name))
        self.assertEqual(self.play.call_args_list, [
            call(self.kill, 23, channel='weapon_fire'), call(self.kill, 23, channel='weapon_fire'),
            call(self.death, 61, channel='weapon_fire'), call(self.normal, 50, channel='weapon_fire')])
        self.assertFalse(self.page._result_audio.timer.isActive())

    def test_fire_ignores_invalid_transitions(self):
        self.page._runtime_events = [dict(event='weapon_fire', weapon='all_weapons', sound=self.normal)]
        self.send(snapshot(5))
        self.send(snapshot(4, state='reloading'))
        self.send(snapshot(3, health=0))
        self.send(snapshot(2))
        other = snapshot(1)
        other['player']['activity'] = 'spectating'
        self.send(other)
        self.send(snapshot(0))
        self.send(snapshot(1, name='weapon_flashbang'))
        self.send(snapshot(0, name='weapon_flashbang'))
        self.send(snapshot(5))
        next_round = snapshot(4)
        next_round['map']['round'] += 1
        self.send(next_round)
        self.play.assert_not_called()

    def test_fire_does_not_consume_awp_or_kill(self):
        self.page._runtime_events = self.page._runtime_events + [
            dict(event='weapon_fire', weapon='weapon_awp', sound=self.miss, volume=32)]
        self.send(snapshot(5))
        self.send(snapshot(4))
        self.play.assert_called_once_with(self.miss, 32, channel='weapon_fire')
        self.send(snapshot(4, 1))
        self.assertEqual(self.play.call_args_list[1:], [
            call(self.kill, 70, channel='awp_kill', duration=.8), call(self.normal, 50, channel='kill')])

    def test_fire_uses_fresh_baseline_after_config_changes(self):
        rule = dict(event='weapon_fire', weapon='all_weapons', sound=self.normal)
        self.page._runtime_events = [dict(rule, enabled=False)]
        self.send(snapshot(5))
        self.send(snapshot(4))
        self.page._runtime_events = [rule]
        self.send(snapshot(3))
        self.play.assert_not_called()
        end = snapshot(2)
        end['round']['phase'] = 'over'
        self.send(end)
        self.play.assert_called_once_with(self.normal, 50, channel='weapon_fire')

    def test_deciding_shot_and_followup_fire_do_not_repeat_kill_or_start_awp_miss(self):
        self.page._runtime_events = self.page._runtime_events + [
            dict(event='weapon_fire', weapon='weapon_awp', sound=self.miss, volume=32)]
        self.send(snapshot(5))
        for ammo in (4, 4, 3, 3):
            end = dict(snapshot(ammo, 1), round={'phase': 'over'})
            end['map']['round'] += 1
            self.send(end)
        fire = call(self.miss, 32, channel='weapon_fire')
        self.assertCountEqual(self.play.call_args_list, [
            fire, call(self.kill, 70, channel='awp_kill', duration=.8),
            call(self.normal, 50, channel='kill'), fire])
        self.assertFalse(self.page._result_audio.timer.isActive())

    def test_late_deciding_shot_after_settlement_without_inventory(self):
        self.page._runtime_events = [dict(event='weapon_fire', weapon='all_weapons', sound=self.normal)]
        self.send(snapshot(5))
        end = dict(snapshot(4), round={'phase': 'over'})
        self.send(dict(end, player={}))
        self.send(dict(end, player={**end['player'], 'weapons': {}}))
        self.send(end)
        self.send(end)
        self.play.assert_called_once_with(self.normal, 50, channel='weapon_fire')

    def test_post_round_fire_requires_living_local_player_and_stops_at_gameover(self):
        self.page._runtime_events = [dict(event='weapon_fire', weapon='all_weapons', sound=self.normal)]
        def over(ammo, **kwargs):
            return dict(snapshot(ammo, **kwargs), round={'phase': 'over'})
        self.send(snapshot(5))
        self.send(over(5))
        self.page._final_death_until = 0
        self.send(over(4))
        self.send(over(3, state='reloading'))
        other = over(2)
        other['player']['steamid'] = 'teammate'
        self.send(other)
        self.send(over(1, health=0, deaths=1))
        self.send(dict(snapshot(5), round={'phase': 'freezetime'}))
        self.send(snapshot(5))
        end = over(4)
        end['map']['phase'] = 'gameover'
        self.send(end)
        self.play.assert_called_once_with(self.normal, 50, channel='weapon_fire')

    def test_fire_and_reload_use_independent_channels(self):
        self.page._runtime_events = [
            dict(event='weapon_fire', weapon='all_weapons', sound=self.normal),
            dict(event='weapon_fire', weapon='weapon_awp', sound=self.normal + '.missing'),
            dict(event='reloading', weapon='weapon_awp', sound=self.death)]
        self.send(snapshot(5))
        self.send(snapshot(4))
        self.send(snapshot(4, state='reloading'))
        self.send(snapshot(5))
        self.assertEqual(self.play.call_args_list, [
            call(self.normal, 50, channel='weapon_fire'), call(self.death, 50, channel='weapon')])

    def test_fire_dialog_and_row(self):
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        editor = AddEventDialog(parent)
        row = EventConfigWidget(parent)
        editor.event_type_combo.setCurrentIndex(10)
        self.assertEqual(editor.weapon_name_input.currentText(), '所有枪械')
        for name in editor.fire_weapon_names:
            weapon = editor.weapon_cn_to_en[name]
            editor.set_config(dict(event='weapon_fire', weapon=weapon, sound=self.normal, volume=43))
            row.set_config(editor.get_config())
            saved = row.get_config()
            self.assertEqual((saved['event'], saved['weapon'], saved['sound'], saved['volume']),
                             ('weapon_fire', weapon, self.normal, 43))
            for widget in (editor, row):
                self.assertNotIn(widget.weapon_en_to_cn['weapon_knife'],
                                 [item.text for item in widget.weapon_name_input.items])
        for widget in (editor, row):
            widget.event_type_combo.setCurrentIndex(5)
            self.assertIn(widget.weapon_en_to_cn['weapon_knife'],
                          [item.text for item in widget.weapon_name_input.items])

    def test_one_shot_two_kills_no_duplicate_and_streak_preserved(self):
        self.send(snapshot(5))
        self.send(snapshot(4, 2))
        self.send(snapshot(4, 2))
        self.assertEqual(self.play.call_args_list, [
            call(self.kill, 70, channel='awp_kill', duration=.8),
            call(self.normal, 50, channel='kill')])
        self.assertEqual(self.page.round_kills, 2)
        self.assertFalse(self.page._result_audio.timer.isActive())

    def test_switch_before_confirmation_and_delayed_kill(self):
        self.send(snapshot(5))
        self.send(snapshot(4, state='holstered'))
        self.play.assert_not_called()
        self.send(snapshot(4, 1, state='holstered'))
        self.assertEqual(self.play.call_args_list, [
            call(self.kill, 70, channel='awp_kill', duration=.8),
            call(self.normal, 50, channel='kill')])
        self.assertFalse(self.page._result_audio.timer.isActive())

    def test_awp_headshot_replaces_only_global_streak_and_preserves_count(self):
        self.page._runtime_events = self.page._runtime_events + [
            dict(event='headshot', sound=self.miss),
            dict(event='headshot', weapon='weapon_awp', sound=self.death, volume=47)]
        self.send(snapshot(5))
        first = snapshot(4, 1)
        first['player']['state']['round_killhs'] = 1
        self.send(first)
        self.send(first)
        second = snapshot(3, 2)
        second['player']['state']['round_killhs'] = 1
        self.send(second)
        self.assertEqual(self.play.call_args_list, [
            call(self.kill, 70, channel='awp_kill', duration=.8),
            call(self.death, 47, channel='kill'),
            call(self.kill, 70, channel='awp_kill', duration=.8),
            call(self.normal, 50, channel='kill')])
        self.assertEqual(self.page.round_kills, 2)

    def test_deciding_awp_headshot_with_late_confirmation(self):
        self.page._runtime_events = self.page._runtime_events + [
            dict(event='headshot', weapon='weapon_awp', sound=self.death, volume=62)]
        self.send(snapshot(5))
        self.send(snapshot(4))
        final = snapshot(4, 1, state='holstered')
        final['player']['state']['round_killhs'] = 1
        final['round']['phase'] = 'over'
        final['map']['round'] += 1
        self.send(final)
        self.send(final)
        self.assertEqual(self.play.call_args_list, [
            call(self.kill, 70, channel='awp_kill', duration=.8), call(self.death, 62, channel='kill')])

    def test_missing_awp_headshot_keeps_global_streak_not_global_headshot(self):
        self.page._runtime_events = self.page._runtime_events + [
            dict(event='headshot', sound=self.miss),
            dict(event='headshot', weapon='weapon_awp', sound=self.death + '.missing')]
        self.send(snapshot(5))
        shot = snapshot(4, 1)
        shot['player']['state']['round_killhs'] = 1
        self.send(shot)
        self.assertEqual(self.play.call_args_list, [
            call(self.kill, 70, channel='awp_kill', duration=.8), call(self.normal, 50, channel='kill')])

    def test_awp_still_plays_when_global_missing(self):
        self.page._runtime_events = [self.result]
        self.send(snapshot(5))
        self.send(snapshot(4, 1))
        self.play.assert_called_once_with(self.kill, 70, channel='awp_kill', duration=.8)

    def test_awp_advances_global_streak_without_extra_weapon_or_headshot_clip(self):
        self.page._runtime_events = [
            self.result, dict(event='headshot', sound=self.death),
            dict(event='weapon_kill', weapon='weapon_awp', sound=self.miss),
            dict(event='kill', is_advanced=True, master_volume=50, sounds_1_5=[
                dict(path=self.normal, volume=80), dict(path=self.death, volume=60)])]
        self.send(snapshot(5))
        shot = snapshot(4, 1)
        shot['player']['state']['round_killhs'] = 1
        self.send(shot)
        self.send(shot)
        self.send(snapshot(3, 2))
        self.assertEqual(self.play.call_args_list, [
            call(self.kill, 70, channel='awp_kill', duration=.8),
            call(self.normal, 40, channel='kill'),
            call(self.kill, 70, channel='awp_kill', duration=.8),
            call(self.death, 30, channel='kill')])

    def test_timeout_works_without_more_gsi_packets(self):
        self.send(snapshot(5))
        self.send(snapshot(4))
        self.send(snapshot(4))
        self.play.assert_not_called()
        pump(520)
        self.play.assert_called_once_with(self.miss, 20, channel='awp_miss', duration=.15)

    def test_death_before_kill_confirmation_clears_timer_and_rearms_on_respawn(self):
        self.send(snapshot(5))
        self.send(snapshot(4))
        self.send(snapshot(4, health=0))
        self.send(snapshot(4, health=0, deaths=1))
        self.send(snapshot(4, health=0, deaths=1))
        self.assertFalse(self.page._result_audio.timer.isActive())
        self.send(snapshot(5, deaths=1))
        self.send(snapshot(5, health=0, deaths=2))
        self.assertEqual(self.play.call_args_list, [call(self.death, 50, channel='death', duration=0)] * 2)

    def test_local_death_already_spectating_is_not_lost_or_repeated(self):
        self.send(snapshot(5))
        dead = snapshot(4, health=0, deaths=1)
        dead['player'].update(activity='spectating', spectarget=3)
        self.send(dead)
        self.send(dead)
        self.play.assert_called_once_with(self.death, 50, channel='death', duration=0)

    def test_only_local_proof_of_death_may_play_on_observer_transition(self):
        self.send(snapshot(5))
        other = snapshot(5, health=0, deaths=1)
        other['player'].update(activity='spectating', steamid='teammate')
        self.send(other)
        self.play.assert_not_called()

    def test_late_death_in_second_end_packet_plays_once(self):
        self.send(snapshot(5))
        self.send(dict(snapshot(5), round={'phase': 'over'}))
        dead = dict(snapshot(5, health=0, deaths=1), round={'phase': 'over'})
        self.send(dead)
        self.send(dead)
        self.play.assert_called_once_with(self.death, 50, channel='death', duration=0)

    def test_delayed_over_packet_beyond_grace_window_is_ignored(self):
        self.send(snapshot(5))
        self.send(dict(snapshot(5), round={'phase': 'over'}))
        self.page._final_death_until = 0
        self.send(dict(snapshot(5, health=0, deaths=1), round={'phase': 'over'}))
        self.play.assert_not_called()

    def test_spectating_round_change_and_reload_cancel_or_ignore(self):
        self.send(snapshot(4))
        self.send(snapshot(5, state='reloading'))
        self.send(snapshot(5))
        spectator = snapshot(4, 1, health=0, deaths=1)
        spectator['player']['steamid'] = 'other'
        self.send(spectator)
        self.send(snapshot(5))
        self.send(snapshot(4))
        changed = snapshot(4)
        changed['map']['round'] = 2
        self.send(changed)
        self.assertFalse(self.page._result_audio.timer.isActive())
        self.play.assert_not_called()

    def test_no_ammo_drop_or_missing_clip_keeps_normal_kill(self):
        self.send(snapshot(5))
        self.send(snapshot(5, 1))
        self.result['sound'] = ''
        self.send(snapshot(4, 2))
        self.assertEqual(self.play.call_args_list, [call(self.normal, 50, channel='kill')] * 2)

    def test_external_kill_ownership(self):
        self.send(snapshot(5))
        with patch('app.ui.integrated_sound_page.owns_kills', return_value=True):
            self.send(snapshot(4, 1))
        self.play.assert_not_called()
        self.assertFalse(self.page._result_audio.timer.isActive())

    def test_profile_preserves_distinct_files_with_same_basename(self):
        from app.logic.config_manager import ConfigManager
        root = Path(self.kill).parent
        for key in ('sound', 'miss_sound'):
            path = root / key / '音效.wav'
            path.parent.mkdir()
            path.write_bytes(key.encode())
            self.result[key] = str(path)
        manager = ConfigManager.__new__(ConfigManager)
        manager.work_dir = str(root)
        manager.presets_file = str(root / 'config.json')
        manager.config = {'gsi_events': [self.result]}
        package = str(root / 'events.zip')
        ok, message = manager.export_config(package, 'test', selections={'gsi': True})
        self.assertTrue(ok, message)
        manager.config = {}
        ok, message = manager.import_config(package, {'gsi': True})
        self.assertTrue(ok, message)
        restored = manager.config['gsi_events'][0]
        for key in ('sound', 'miss_sound'):
            self.assertEqual(Path(restored[key]).read_bytes(), key.encode())
        self.assertEqual((restored['duration'], restored['miss_duration']), (.8, .15))

    def test_editor_list_and_reopen_preserve_both_clips(self):
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        editor = AddEventDialog(parent)
        row = EventConfigWidget(parent)
        editor.set_config(self.result)
        row.set_config(editor.get_config())
        editor.set_config(row.get_config())
        self.assertTrue(editor.weapon_name_input.isHidden())
        self.assertFalse(editor.result_container.isHidden())
        self.assertEqual(editor.get_config()['weapon'], 'weapon_awp')
        for key, value in self.result.items():
            self.assertEqual(editor.get_config()[key], value)
        editor.set_config(dict(event='player_death', sound=self.death))
        row.set_config(editor.get_config())
        self.assertTrue(editor.result_container.isHidden())
        self.assertTrue(row.weapon_name_input.isHidden())
        self.assertEqual(row.get_config()['event'], 'player_death')
        self.assertNotIn('miss_sound', row.get_config())

    def test_burst_reuses_player_and_resets_position(self):
        with wave.open(self.normal, 'wb') as stream:
            stream.setparams((1, 2, 8000, 0, 'NONE', ''))
            stream.writeframes(b'\0\0' * 24000)
        player = SoundPlayer()
        self.addCleanup(pump, 150)
        self.addCleanup(player.stop_all)
        player.play_sound(self.normal, 0, channel='weapon_fire')
        pump(350)
        first = player._players[0]['player']
        self.assertGreater(first.position(), 0)
        player.play_sound(self.normal, 0, channel='weapon_fire')
        self.assertIs(player._players[0]['player'], first)
        self.assertEqual(first.position(), 0)
        pump(150)
        self.assertGreater(first.position(), 0)
        player.stop_all(keep_kill=True)
        self.assertFalse(player._players)

    def test_duration_limit_isolated_from_other_channels_and_replacements(self):
        with wave.open(self.kill, 'wb') as stream:
            stream.setparams((1, 2, 8000, 0, 'NONE', ''))
            stream.writeframes(b'\0\0' * 24000)
        player = SoundPlayer()
        self.addCleanup(pump, 150)  # Qt releases the file on deferred deletion.
        for channel in ('kill', 'death'):
            self.addCleanup(player.stop_channel, channel)
        player.play_sound(self.kill, 0, channel='death')
        player.play_sound(self.kill, 0, channel='kill', duration=.12)
        pump(480)
        self.assertEqual([p['channel'] for p in player._players if not p['finished']], ['death'])
        player.play_sound(self.kill, 0, channel='kill', duration=.15)
        pump(60)
        player.play_sound(self.kill, 0, channel='kill')
        pump(300)
        self.assertEqual([p['channel'] for p in player._players if not p['finished']], ['death', 'kill'])
