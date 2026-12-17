#!/usr/bin/env python3
"""Unit tests for udiNodeState persistence, shutdown flush, and udiYoSwitch Phase 1 pilot."""

import importlib
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

for mod in [
    'dateutil', 'dateutil.tz', 'dateutil.parser',
    'requests', 'paho', 'paho.mqtt', 'paho.mqtt.client',
]:
    if mod not in sys.modules:
        sys.modules[mod] = MagicMock()

if 'udi_interface' not in sys.modules:
    mock_udi = MagicMock()

    class MockNode:
        def __init__(self, polyglot=None, primary=None, address=None, name=None):
            self.poly = polyglot
            self.primary = primary
            self.address = address
            self.name = name
            self.drivers = []

        def setDriver(self, *args, **kwargs):
            pass

        def reportCmd(self, *args, **kwargs):
            pass

        def reportDrivers(self):
            pass

    mock_udi.Node = MockNode
    sys.modules['udi_interface'] = mock_udi

sys.path.insert(0, '.')

import udiNodeState
from udiYoSwitchV4 import udiYoSwitch


def _make_node(address='sw_01', custom_data=None, custom_params=None, db_drivers=None):
    poly = MagicMock()
    poly.customData = {} if custom_data is None else custom_data
    params_dict = {} if custom_params is None else custom_params
    poly.getCustomParams.return_value = params_dict
    poly.customParams = params_dict
    poly.getNode.return_value = MagicMock()
    poly.getValidAddress.side_effect = lambda a: str(a)[:14]
    poly.getValidName.side_effect = lambda n: str(n)
    if db_drivers is not None:
        poly.db_getNodeDrivers.return_value = db_drivers
    else:
        poly.db_getNodeDrivers.return_value = []
        poly.db_getNodeDriver.return_value = None

    node = MagicMock()
    node.id = 'YOSWITCH'
    node.address = address
    node.primary = 'setup'
    node.poly = poly
    node._retained_state_record = None
    return node, poly


class TestNodeStateStorage(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_cwd = os.getcwd()
        os.chdir(self.tmpdir.name)
        self.state_dir_patch = patch.object(
            udiNodeState,
            'STATE_DIR',
            os.path.join(self.tmpdir.name, 'state'),
        )
        self.state_dir_patch.start()

    def tearDown(self):
        self.state_dir_patch.stop()
        os.chdir(self.orig_cwd)
        self.tmpdir.cleanup()

    def test_save_writes_customdata_primary_and_atomic_backup(self):
        node, poly = _make_node('addr01')
        wrote = udiNodeState.save_node_state(
            node,
            state={'power': 'on'},
            params={'on_delay': 5, 'led_status': 1},
            drivers={'ST': {'value': 1, 'uom': 25}, 'GV1': {'value': 300, 'uom': 57}},
        )
        self.assertTrue(wrote)
        self.assertIn('node_state_addr01', poly.customData)

        cd_record = json.loads(poly.customData['node_state_addr01'])
        self.assertEqual(cd_record['state']['power'], 'on')
        self.assertEqual(cd_record['params']['on_delay'], 5)

        backup_path = os.path.join(udiNodeState.STATE_DIR, 'addr01.json')
        self.assertTrue(os.path.exists(backup_path))
        with open(backup_path, 'r') as fh:
            disk_record = json.load(fh)
        self.assertEqual(disk_record['state']['power'], 'on')
        self.assertEqual(disk_record['drivers']['GV1']['value'], 300)

        # Identical save without force should be suppressed
        wrote_again = udiNodeState.save_node_state(
            node,
            state={'power': 'on'},
            params={'on_delay': 5, 'led_status': 1},
            drivers={'ST': {'value': 1, 'uom': 25}, 'GV1': {'value': 300, 'uom': 57}},
        )
        self.assertFalse(wrote_again)
        # Force=True flushes even if unchanged (used during shutdown)
        self.assertTrue(udiNodeState.save_node_state(node, force=True))

    def test_load_fallback_hierarchy_backup_legacy_and_pg3_db(self):
        # 1. customData takes precedence over backup file
        custom_data = {
            'node_state_addr01': json.dumps({
                'schema_version': 1,
                'node_id': 'YOSWITCH',
                'address': 'addr01',
                'updated_at': 100,
                'state': {'power': 'on'},
                'params': {'on_delay': 12},
                'drivers': {'ST': {'value': 1, 'uom': 25}},
            })
        }
        node, _ = _make_node('addr01', custom_data=custom_data)
        os.makedirs(udiNodeState.STATE_DIR, exist_ok=True)
        with open(os.path.join(udiNodeState.STATE_DIR, 'addr01.json'), 'w') as fh:
            json.dump({'state': {'power': 'off'}, 'params': {}, 'drivers': {}}, fh)

        loaded = udiNodeState.load_node_state(node)
        self.assertEqual(loaded['state']['power'], 'on')
        self.assertEqual(loaded['params']['on_delay'], 12)

        # 2. Backup file fallback backfills customData when customData is empty
        node2, poly2 = _make_node('addr02')
        with open(os.path.join(udiNodeState.STATE_DIR, 'addr02.json'), 'w') as fh:
            json.dump({'state': {'power': 'off'}, 'params': {'led_status': 0}, 'drivers': {'GV9': {'value': 0, 'uom': 25}}}, fh)

        loaded2 = udiNodeState.load_node_state(node2)
        self.assertEqual(loaded2['state']['power'], 'off')
        self.assertIn('node_state_addr02', poly2.customData)

        # 3. Corrupted backup file falls back cleanly to legacy <addr>.json
        node3, poly3 = _make_node('addr03')
        with open(os.path.join(udiNodeState.STATE_DIR, 'addr03.json'), 'w') as fh:
            fh.write('{corrupt-json')
        with open('addr03.json', 'w') as fh:
            json.dump({'dim': 75, 'dim_up': 90}, fh)

        loaded3 = udiNodeState.load_node_state(node3, legacy_keys=('dim', 'dim_up'))
        self.assertEqual(loaded3['params'], {'dim': 75, 'dim_up': 90})
        self.assertIn('node_state_addr03', poly3.customData)

        # 4. PG3 DB fallback ignores sentinel 99 and None
        db_drivers = [
            {'driver': 'ST', 'value': '1', 'uom': 25},
            {'driver': 'GV1', 'value': '180', 'uom': 57},
            {'driver': 'GV9', 'value': '99', 'uom': 25},
        ]
        node4, poly4 = _make_node('addr04', db_drivers=db_drivers)
        loaded4 = udiNodeState.load_node_state(node4, driver_map=udiYoSwitch._SWITCH_DRIVER_MAP)
        self.assertEqual(loaded4['state']['power'], 'on')
        self.assertEqual(loaded4['params']['on_delay'], 3)
        self.assertNotIn('led_status', loaded4['params'])
        self.assertIn('node_state_addr04', poly4.customData)

    def test_merge_never_clobbers_with_none_or_99(self):
        node, _ = _make_node('addr05')
        udiNodeState.save_node_state(
            node,
            state={'power': 'on'},
            params={'led_status': 1},
            drivers={'ST': {'value': 1, 'uom': 25}, 'GV9': {'value': 1, 'uom': 25}},
        )
        udiNodeState.save_node_state(
            node,
            state={'power': None},
            params={'led_status': 99},
            drivers={'ST': {'value': 99, 'uom': 25}, 'GV9': {'value': None, 'uom': 25}},
        )
        loaded = udiNodeState.load_node_state(node)
        self.assertEqual(loaded['state']['power'], 'on')
        self.assertEqual(loaded['params']['led_status'], 1)
        self.assertEqual(loaded['drivers']['ST']['value'], 1)

    def test_save_all_node_states_flushes_persistable_nodes_only(self):
        class PersistableNode:
            def __init__(self, address):
                self.address = address
                self.calls = []

            def persist_state(self, force=False):
                self.calls.append(force)
                return True

        class PlainNode:
            def __init__(self, address):
                self.address = address

        node_a = PersistableNode('a1')
        node_b = PlainNode('b1')

        poly = MagicMock()
        poly.getNodes.return_value = {'a1': node_a, 'b1': node_b}

        flushed = udiNodeState.save_all_node_states(poly)
        self.assertEqual(flushed, 1)
        self.assertEqual(node_a.calls, [True])


class TestRetainModeConfig(unittest.TestCase):
    def test_retain_mode_resolution_and_precedence(self):
        # Default -> passive
        n_default, _ = _make_node('sw1')
        self.assertEqual(udiNodeState.get_node_retain_mode(n_default), 'passive')

        # RETAIN_STATE_NODES comma-separated
        n_list, _ = _make_node('sw2', custom_params={'RETAIN_STATE_NODES': 'sw1, sw2, sw3'})
        self.assertEqual(udiNodeState.get_node_retain_mode(n_list), 'all')

        # Per-node RETAIN_STATE_<address> overrides RETAIN_STATE_NODES and normalizes aliases
        for raw, expected in [
            ('off', 'off'),
            ('passive', 'passive'),
            ('params', 'params'),
            ('state', 'state'),
            ('all', 'all'),
            ('true', 'all'),
            ('1', 'all'),
            ('false', 'passive'),
            ('0', 'passive'),
        ]:
            n_override, _ = _make_node(
                'sw2',
                custom_params={
                    'RETAIN_STATE_NODES': 'sw2',
                    'RETAIN_STATE_SW2': raw,
                },
            )
            self.assertEqual(udiNodeState.get_node_retain_mode(n_override), expected)

        # RETAIN_STATE_DEFAULT fallback
        n_global, _ = _make_node('sw4', custom_params={'RETAIN_STATE_DEFAULT': 'params'})
        self.assertEqual(udiNodeState.get_node_retain_mode(n_global), 'params')


class TestUdiYoSwitchRetentionPilot(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.state_dir_patch = patch.object(
            udiNodeState,
            'STATE_DIR',
            os.path.join(self.tmpdir.name, 'state'),
        )
        self.state_dir_patch.start()

    def tearDown(self):
        self.state_dir_patch.stop()
        self.tmpdir.cleanup()

    def _build_switch(self, address='sw_pilot', model_name='YS5705', custom_data=None, custom_params=None):
        poly = MagicMock()
        poly.customData = {} if custom_data is None else custom_data
        params_dict = {} if custom_params is None else custom_params
        poly.getCustomParams.return_value = params_dict
        poly.customParams = params_dict
        poly.getValidAddress.side_effect = lambda a: str(a)[:14]
        poly.getValidName.side_effect = lambda n: str(n)
        poly.getNode.return_value = MagicMock()
        poly.db_getNodeDrivers.return_value = []
        poly.db_getNodeDriver.return_value = None

        dev_info = {
            'modelName': model_name,
            'name': 'Pilot Switch',
            'type': 'Switch',
            'deviceId': 'd88b4c01000099',
        }
        yo_access = MagicMock()

        with patch.object(udiYoSwitch, 'wait_for_node_done', return_value=None):
            node = udiYoSwitch(poly, 'setup', address, 'Pilot Switch', yo_access, dev_info)

        node.node_ready = True
        node.system_ready = True
        node.configDone = True

        mock_ys = MagicMock()
        mock_ys.check_system_online.return_value = True
        mock_ys.suspended = False
        mock_ys.get_report_time.return_value = 1700000000
        mock_ys.get_data.return_value = None
        node.yoSwitch = mock_ys
        return node, poly, mock_ys

    def test_commands_persist_state_and_params_and_restore_on_restart_passive(self):
        shared_cd = {}
        node1, poly1, _ = self._build_switch(custom_data=shared_cd)

        node1.set_switch_on()
        node1.program_delays({'query': {'ondelay.uom44': 4, 'offdelay.uom44': 9}})
        node1.set_attributes({'value': 0})

        # Simulate restart: fresh node instance with same customData + state dir
        with patch.object(udiYoSwitch, 'my_setDriver') as mock_set_drv, \
             patch.object(udiYoSwitch, 'wait_for_node_done', return_value=None), \
             patch('time.sleep', return_value=None), \
             patch('udiYoSwitchV4.YoLinkSwitch') as mock_ys_cls:
            dev_info = {'modelName': 'YS5705', 'name': 'Pilot Switch', 'type': 'Switch', 'deviceId': 'd88b4c01000099'}
            poly2 = MagicMock()
            poly2.customData = shared_cd
            poly2.getCustomParams.return_value = {}
            poly2.customParams = {}
            poly2.getNode.return_value = MagicMock()
            poly2.db_getNodeDrivers.return_value = []
            node2 = udiYoSwitch(poly2, 'setup', 'sw_pilot', 'Pilot Switch', MagicMock(), dev_info)

            self.assertEqual(node2.onDelay, 4)
            self.assertEqual(node2.offDelay, 9)
            self.assertEqual(node2._led_state, 0)
            self.assertEqual(node2.last_state, 'on')
            self.assertIsNone(node2._last_reported_state)
            mock_set_drv.assert_any_call('ST', 1, 25)
            mock_set_drv.assert_any_call('GV0', 1, 25)
            mock_set_drv.assert_any_call('GV1', 240, 57)
            mock_set_drv.assert_any_call('GV2', 540, 57)
            mock_set_drv.assert_any_call('GV9', 0, 25)

            # Passive default start must NOT actuate device
            mock_ys = MagicMock()
            mock_ys.check_system_online.return_value = True
            mock_ys_cls.return_value = mock_ys
            node2.configDone = True
            node2.start()

            mock_ys.setState.assert_not_called()
            mock_ys.set_attributes.assert_not_called()
            mock_ys.setDelayList.assert_not_called()

    def test_offline_startup_preserves_retained_power_driver(self):
        shared_cd = {}
        node1, _, _ = self._build_switch(custom_data=shared_cd)
        node1.set_switch_on()

        with patch('time.sleep', return_value=None), \
             patch('udiYoSwitchV4.YoLinkSwitch') as mock_ys_cls:
            mock_ys = MagicMock()
            mock_ys.check_system_online.return_value = False
            mock_ys_cls.return_value = mock_ys

            node2, _, _ = self._build_switch(custom_data=shared_cd)
            with patch.object(node2, 'my_setDriver') as mock_drv:
                node2.start()
                mock_drv.assert_any_call('GV30', 0)
                mock_drv.assert_any_call('GV20', 2)
                self.assertNotIn(unittest.mock.call('ST', 0), mock_drv.call_args_list)

    def test_active_restore_modes_startup_and_model_guards(self):
        # Pre-populate retained state: power='on', led_status=1, on_delay=5
        seed_cd = {}
        seed_node, _, _ = self._build_switch(address='sw_act', custom_data=seed_cd)
        seed_node.set_switch_on()
        seed_node.set_attributes({'value': 1})
        seed_node.program_delays({'query': {'ondelay.uom44': 5, 'offdelay.uom44': 0}})

        # 1. 'all' mode reconciles mismatched live device (off, led=off) on YS5705
        with patch('time.sleep', return_value=None), \
             patch('udiYoSwitchV4.YoLinkSwitch') as mock_ys_cls:
            mock_ys = MagicMock()
            mock_ys.check_system_online.return_value = True
            mock_ys.get_data.side_effect = lambda *args: 'closed' if args == ('state',) else ('off' if args == ('status', 'led') else None)
            mock_ys_cls.return_value = mock_ys

            node, _, _ = self._build_switch(
                address='sw_act',
                model_name='YS5705',
                custom_data=seed_cd,
                custom_params={'RETAIN_STATE_sw_act': 'all'},
            )
            node.start()
            mock_ys.setState.assert_called_once_with('ON')
            mock_ys.set_attributes.assert_called_once_with({'led': {'status': 'on'}})
            mock_ys.setDelayList.assert_not_called()

        # 2. 'all' mode skips redundant commands when live device already matches
        with patch('time.sleep', return_value=None), \
             patch('udiYoSwitchV4.YoLinkSwitch') as mock_ys_cls:
            mock_ys = MagicMock()
            mock_ys.check_system_online.return_value = True
            mock_ys.get_data.side_effect = lambda *args: 'open' if args == ('state',) else ('on' if args == ('status', 'led') else None)
            mock_ys_cls.return_value = mock_ys

            node, _, _ = self._build_switch(
                address='sw_act',
                model_name='YS5705',
                custom_data=seed_cd,
                custom_params={'RETAIN_STATE_sw_act': 'all'},
            )
            node.start()
            mock_ys.setState.assert_not_called()
            mock_ys.set_attributes.assert_not_called()

        # 3. 'params' mode only reconciles LED, never power
        with patch('time.sleep', return_value=None), \
             patch('udiYoSwitchV4.YoLinkSwitch') as mock_ys_cls:
            mock_ys = MagicMock()
            mock_ys.check_system_online.return_value = True
            mock_ys.get_data.side_effect = lambda *args: 'closed' if args == ('state',) else ('off' if args == ('status', 'led') else None)
            mock_ys_cls.return_value = mock_ys

            node, _, _ = self._build_switch(
                address='sw_act',
                model_name='YS5705',
                custom_data=seed_cd,
                custom_params={'RETAIN_STATE_sw_act': 'params'},
            )
            node.start()
            mock_ys.setState.assert_not_called()
            mock_ys.set_attributes.assert_called_once_with({'led': {'status': 'on'}})

        # 4. 'state' mode only reconciles power, never LED
        with patch('time.sleep', return_value=None), \
             patch('udiYoSwitchV4.YoLinkSwitch') as mock_ys_cls:
            mock_ys = MagicMock()
            mock_ys.check_system_online.return_value = True
            mock_ys.get_data.side_effect = lambda *args: 'closed' if args == ('state',) else ('off' if args == ('status', 'led') else None)
            mock_ys_cls.return_value = mock_ys

            node, _, _ = self._build_switch(
                address='sw_act',
                model_name='YS5705',
                custom_data=seed_cd,
                custom_params={'RETAIN_STATE_sw_act': 'state'},
            )
            node.start()
            mock_ys.setState.assert_called_once_with('ON')
            mock_ys.set_attributes.assert_not_called()

        # 5. YS5706 / YS5716 skip LED set_attributes even in 'all' mode
        for model in ('YS5706', 'YS5716'):
            with patch('time.sleep', return_value=None), \
                 patch('udiYoSwitchV4.YoLinkSwitch') as mock_ys_cls:
                mock_ys = MagicMock()
                mock_ys.check_system_online.return_value = True
                mock_ys.get_data.side_effect = lambda *args: 'closed' if args == ('state',) else None
                mock_ys_cls.return_value = mock_ys

                node, _, _ = self._build_switch(
                    address='sw_act',
                    model_name=model,
                    custom_data=seed_cd,
                    custom_params={'RETAIN_STATE_sw_act': 'all'},
                )
                node.start()
                mock_ys.setState.assert_called_once_with('ON')
                mock_ys.set_attributes.assert_not_called()

    def test_offline_to_online_recovery_reconciles_once_with_cooldown(self):
        seed_cd = {}
        node, _, mock_ys = self._build_switch(
            address='sw_rec',
            model_name='YS5705',
            custom_data=seed_cd,
            custom_params={'RETAIN_STATE_sw_rec': 'all'},
        )
        node.set_switch_on()
        node.set_attributes({'value': 1})
        mock_ys.reset_mock()

        # Device goes offline
        mock_ys.get_message_type.return_value = ('event', 'Report')
        mock_ys.check_system_online.return_value = False
        node.updateData()
        self.assertTrue(node._was_offline)

        # Device returns online reporting 'closed' -> active restore pushes 'ON' and preserves target
        mock_ys.check_system_online.return_value = True
        mock_ys.get_data.side_effect = lambda *args: 'closed' if args == ('state',) else ('off' if args == ('status', 'led') else None)
        node.updateData()
        self.assertFalse(node._was_offline)
        mock_ys.setState.assert_called_once_with('ON')
        mock_ys.set_attributes.assert_called_once_with({'led': {'status': 'on'}})

        # Target in retained state must STILL be 'on' (not overwritten by pre-restore packet)
        loaded = udiNodeState.load_node_state(node)
        self.assertEqual(loaded['state']['power'], 'on')

        # Another brief offline/online bounce within 30s cooldown should NOT re-fire
        mock_ys.reset_mock()
        mock_ys.check_system_online.return_value = False
        node.updateData()
        mock_ys.check_system_online.return_value = True
        node.updateData()
        mock_ys.setState.assert_not_called()

    def test_node_stop_and_controller_stops_flush_state(self):
        node, _, mock_ys = self._build_switch(address='sw_stop')
        node.set_switch_on()
        with patch.object(node, 'persist_state', wraps=node.persist_state) as mock_persist:
            node.stop()
            mock_persist.assert_called_once_with(force=True)
            mock_ys.shut_down.assert_called_once()

        # Test both controller stop() handlers invoke save_all_node_states
        for mod_name in ('udi-YoLink', 'udiYoLinkLocal'):
            sys.modules.pop(mod_name, None)
            mod = importlib.import_module(mod_name)
            ctrl = MagicMock()
            ctrl.nodeDefineDone = True
            ctrl.node = MagicMock()
            ctrl.yoAccess = MagicMock()
            ctrl.yoLocal = MagicMock()
            ctrl.poly = MagicMock()

            with patch.object(mod, 'save_all_node_states') as mock_save_all, \
                 patch.object(mod, 'exit', create=True) as mock_exit:
                mod.YoLinkSetup.stop(ctrl)
                mock_save_all.assert_called_once_with(ctrl.poly)
                ctrl.yoAccess.shut_down.assert_called_once()
                ctrl.poly.stop.assert_called_once()
                mock_exit.assert_called_once()

    def test_yolink_setInitState_event_sets_reinit_flag_and_refreshes(self):
        from yolink_mqtt_classV4 import YoLinkMQTTDevice

        yo_access = MagicMock()
        yo_access.access_mode = ['cloud']
        dev_info = {'deviceId': 'dev123', 'name': 'Switch1', 'type': 'Switch', 'token': 'tok'}
        with patch.object(YoLinkMQTTDevice, 'timezoneOffsetSec', return_value=0):
            dev = YoLinkMQTTDevice(yo_access, dev_info, MagicMock(), subscribe_mqtt=False)
        dev.lastUpdateTime = 1000

        with patch.object(dev, 'refreshDevice') as mock_refresh_dev, \
             patch.object(dev, 'refreshSchedules') as mock_refresh_sched:
            dev.updateCallbackStatus({
                'event': 'Switch.setInitState',
                'time': 2000,
                'data': {'state': 'closed'},
            })
            self.assertTrue(dev.reinit_detected)
            mock_refresh_dev.assert_called_once()
            mock_refresh_sched.assert_called_once()

    def test_brief_power_blink_setInitState_and_report_mismatch_reconcile_without_offline(self):
        node, _, mock_ys = self._build_switch(
            address='sw_blink',
            model_name='YS5705',
            custom_params={'RETAIN_STATE_sw_blink': 'all'},
        )
        node.set_switch_on()
        node.set_attributes({'value': 1})
        node._was_offline = False
        mock_ys.reset_mock()

        # Case A: setInitState event (without ever going offline) reconciles back to retained target
        mock_ys.get_message_type.return_value = ('event', 'setInitState')
        mock_ys.reinit_detected = True
        mock_ys.check_system_online.return_value = True
        mock_ys.get_data.side_effect = lambda *args: 'closed' if args == ('state',) else ('off' if args == ('status', 'led') else None)
        node.updateData()

        self.assertFalse(mock_ys.reinit_detected)
        mock_ys.setState.assert_called_once_with('ON')
        mock_ys.set_attributes.assert_called_once_with({'led': {'status': 'on'}})
        self.assertEqual(udiNodeState.load_node_state(node)['state']['power'], 'on')

        # Case B: boot Report with mismatched state/LED (after cooldown) reconciles without prior offline
        node._last_active_restore_ts = 0.0
        mock_ys.reset_mock()
        mock_ys.get_message_type.return_value = ('event', 'Report')
        node.updateData()

        mock_ys.setState.assert_called_once_with('ON')
        mock_ys.set_attributes.assert_called_once_with({'led': {'status': 'on'}})
        self.assertEqual(udiNodeState.load_node_state(node)['state']['power'], 'on')

    def test_physical_status_change_updates_retained_state_even_in_active_mode(self):
        node, _, mock_ys = self._build_switch(
            address='sw_phys',
            model_name='YS5705',
            custom_params={'RETAIN_STATE_sw_phys': 'all'},
        )
        node.set_switch_on()
        node._was_offline = False
        mock_ys.reset_mock()

        # Real physical StatusChange to 'closed' must NOT be overridden; retained state updates to 'off'
        mock_ys.get_message_type.return_value = ('event', 'StatusChange')
        mock_ys.check_system_online.return_value = True
        mock_ys.get_data.side_effect = lambda *args: 'closed' if args == ('state',) else None
        node.updateData()

        mock_ys.setState.assert_not_called()
        self.assertEqual(udiNodeState.load_node_state(node)['state']['power'], 'off')

    def test_retain_mode_conversions_and_persisted_override(self):
        self.assertEqual(udiNodeState.retain_mode_to_int('off'), 0)
        self.assertEqual(udiNodeState.retain_mode_to_int('passive'), 1)
        self.assertEqual(udiNodeState.retain_mode_to_int('params'), 2)
        self.assertEqual(udiNodeState.retain_mode_to_int('state'), 3)
        self.assertEqual(udiNodeState.retain_mode_to_int('all'), 4)
        self.assertEqual(udiNodeState.int_to_retain_mode(0), 'off')
        self.assertEqual(udiNodeState.int_to_retain_mode('4'), 'all')
        self.assertIsNone(udiNodeState.int_to_retain_mode(99))
        self.assertIsNone(udiNodeState.int_to_retain_mode('invalid'))
        self.assertIsNone(udiNodeState.int_to_retain_mode(True))

        shared_cd = {}
        node1, _, _ = self._build_switch(
            address='sw_mode_persist',
            model_name='YS5708',
            custom_data=shared_cd,
            custom_params={'RETAIN_STATE_DEFAULT': 'passive'},
        )
        self.assertEqual(node1.set_node_retain_mode('4'), 'all')
        # Subsequent merge save must preserve retain_mode
        node1.persist_state(power='on', force=True)
        self.assertEqual(udiNodeState.get_node_retain_mode(node1), 'all')

        # Even setting 'off' must persist and override RETAIN_STATE_DEFAULT on restart
        self.assertEqual(node1.set_node_retain_mode(0), 'off')
        node2, _, _ = self._build_switch(
            address='sw_mode_persist',
            model_name='YS5708',
            custom_data=shared_cd,
            custom_params={'RETAIN_STATE_DEFAULT': 'all'},
        )
        self.assertEqual(udiNodeState.get_node_retain_mode(node2), 'off')


if __name__ == '__main__':
    unittest.main()
