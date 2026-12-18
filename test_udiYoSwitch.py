#!/usr/bin/env python3
"""
Unit test harness for udiYoSwitch (udiYoSwitchV4.py).
Tests device model initialization, state updates, command processing,
and ghost-trigger protection / press-event deduplication for dual switch models (YS5708/YS5709).
"""

import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch, call

# Ensure mock dependencies exist if running in an environment without them installed
for mod in [
    'dateutil', 'dateutil.tz', 'dateutil.parser',
    'requests', 'paho', 'paho.mqtt', 'paho.mqtt.client'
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

# Ensure repository root is on sys.path
sys.path.insert(0, '.')
from udiYoSwitchV4 import udiYoSwitch


class TestUdiYoSwitchBase(unittest.TestCase):
    """Base setup helper for udiYoSwitch test cases."""

    def create_switch_node(self, model_name='YS5708-EC', dev_type='Switch', name='TestSwitch', address='test_addr'):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        state_patch = patch('udiNodeState.STATE_DIR', tmpdir.name)
        state_patch.start()
        self.addCleanup(state_patch.stop)

        poly = MagicMock()
        poly.getValidAddress.side_effect = lambda a: str(a)[:14]
        poly.getValidName.side_effect = lambda n: str(n)
        poly.getNode.return_value = MagicMock()

        dev_info = {
            'modelName': model_name,
            'name': name,
            'type': dev_type,
            'deviceId': 'd88b4c01000001'
        }
        dev_access = MagicMock()

        # Prevent wait_for_node_done from blocking during unit tests
        with patch.object(udiYoSwitch, 'wait_for_node_done', return_value=None):
            node = udiYoSwitch(poly, address, address, name, dev_access, dev_info)

        node.node_ready = True
        node.system_ready = True
        node.configDone = True

        # Attach a mock YoLinkSwitch device
        mock_yo_switch = MagicMock()
        mock_yo_switch.check_system_online.return_value = True
        mock_yo_switch.suspended = False
        mock_yo_switch.get_report_time.return_value = 1700000000
        mock_yo_switch.lastUpdate.return_value = 1700000000
        node.yoSwitch = mock_yo_switch

        return node, poly, mock_yo_switch


class TestModelConfiguration(TestUdiYoSwitchBase):
    """Tests model identification and driver configuration."""

    def test_dual_switch_ys5708_configuration(self):
        node, poly, _ = self.create_switch_node(model_name='YS5708')
        self.assertEqual(node.id, 'YOSWITCH')
        self.assertEqual(node.nbr_keys, 2)
        self.assertEqual(node.max_remote_keys, 8)
        self.assertFalse(node.support_power)
        self.assertFalse(node.support_battery)

    def test_dual_switch_ys5709_battery_configuration(self):
        node, poly, _ = self.create_switch_node(model_name='YS5709')
        self.assertEqual(node.id, 'YOSWITCHBAT')
        self.assertEqual(node.nbr_keys, 2)
        self.assertEqual(node.max_remote_keys, 8)
        self.assertTrue(node.support_battery)
        self.assertFalse(node.support_power)

    def test_power_switch_ys5716_configuration(self):
        node, poly, _ = self.create_switch_node(model_name='YS5716')
        self.assertEqual(node.id, 'YOSWITCHPWR')
        self.assertEqual(node.nbr_keys, 0)
        self.assertTrue(node.support_power)
        self.assertFalse(node.support_battery)

    def test_standard_switch_configuration(self):
        node, poly, _ = self.create_switch_node(model_name='YS5705')
        self.assertEqual(node.id, 'YOSWITCH')
        self.assertEqual(node.nbr_keys, 0)
        self.assertFalse(node.support_power)
        self.assertFalse(node.support_battery)


class TestGhostTriggerProtection(TestUdiYoSwitchBase):
    """Tests ghost-trigger prevention, baseline capture, Report filtering, and deduplication for YS5708/YS5709."""

    def setUp(self):
        self.node, self.poly, self.mock_switch = self.create_switch_node(model_name='YS5708')
        # Setup mock child key nodes
        self.mock_key0 = MagicMock()
        self.mock_key1 = MagicMock()
        self.node.keys = {0: self.mock_key0, 1: self.mock_key1}

    def test_startup_baseline_capture_ignores_stale_event(self):
        """Historical event snapshot present at startup must be captured as baseline and ignored."""
        startup_packet = {
            'event': 'Switch.getState',
            'time': 1000,
            'msgid': 'msg_init',
            'data': {
                'event': {'keyMask': 1, 'type': 'Press'},
                'state': 'closed'
            }
        }
        self.node._last_status_packet = startup_packet
        self.node._capture_press_baseline(self.mock_switch)

        self.assertIsNotNone(self.node._last_processed_press_signature)
        self.assertEqual(self.node._last_processed_press_signature, (1000, 'msg_init', 1, 'Press'))

        # When getState or initial update runs, no command should be dispatched
        self.mock_switch.get_message_type.return_value = ('method', 'getState')
        self.mock_switch.get_data.side_effect = lambda *args: 'closed' if args[0] == 'state' else None
        self.node.updateData()

        self.mock_key0.send_command.assert_not_called()
        self.mock_key1.send_command.assert_not_called()

    def test_report_packet_is_ignored(self):
        """Switch.Report heartbeat packets containing event payloads must NEVER dispatch commands."""
        report_packet = {
            'event': 'Switch.Report',
            'time': 2000,
            'msgid': 'msg_report_123',
            'data': {
                'event': {'keyMask': 1, 'type': 'Press'},
                'state': 'closed'
            }
        }
        self.node._last_status_packet = report_packet
        self.mock_switch.get_message_type.return_value = ('event', 'Report')
        self.mock_switch.get_data.side_effect = lambda *args: 'closed' if args[0] == 'state' else None

        self.node.updateData()

        self.mock_key0.send_command.assert_not_called()
        self.mock_key1.send_command.assert_not_called()

    def test_valid_short_press_event_dispatched_and_deduplicated(self):
        """Live Switch.Alert packet triggers send_command and deduplicates repeated calls."""
        alert_packet = {
            'event': 'Switch.Alert',
            'time': 3000,
            'msgid': 'msg_alert_key0',
            'data': {
                'event': {'keyMask': 1, 'type': 'Press'},  # keyMask 1 -> key 0
                'state': 'open'
            }
        }
        self.node._last_status_packet = alert_packet
        self.mock_switch.get_message_type.return_value = ('event', 'Alert')
        self.mock_switch.get_data.side_effect = lambda *args: 'open' if args[0] == 'state' else None

        self.node.updateData()

        # Key 0 receives the short press
        self.mock_key0.send_command.assert_called_once_with('Press')
        self.mock_key1.send_command.assert_not_called()
        self.assertEqual(self.node._last_processed_press_signature, (3000, 'msg_alert_key0', 1, 'Press'))

        # Duplicate delivery / poll should NOT fire again
        self.mock_key0.reset_mock()
        self.node.updateData()
        self.mock_key0.send_command.assert_not_called()

    def test_valid_long_press_on_second_key(self):
        """Live LongPress on key 1 (keyMask=2) triggers key 1 correctly."""
        alert_packet = {
            'event': 'Switch.Alert',
            'time': 4000,
            'msgid': 'msg_alert_key1',
            'data': {
                'event': {'keyMask': 2, 'type': 'LongPress'},  # keyMask 2 -> key 1
                'state': 'open'
            }
        }
        self.node._last_status_packet = alert_packet
        self.mock_switch.get_message_type.return_value = ('event', 'Alert')
        self.mock_switch.get_data.side_effect = lambda *args: 'open' if args[0] == 'state' else None

        self.node.updateData()

        self.mock_key1.send_command.assert_called_once_with('LongPress')
        self.mock_key0.send_command.assert_not_called()
        self.assertEqual(self.node._last_processed_press_signature, (4000, 'msg_alert_key1', 2, 'LongPress'))

    def test_invalid_or_zero_keymask_handled_safely(self):
        """A keyMask of 0 or invalid type should not cause math errors or fire commands."""
        packet = {
            'event': 'Switch.Alert',
            'time': 5000,
            'msgid': 'msg_zero',
            'data': {
                'event': {'keyMask': 0, 'type': 'Press'},
                'state': 'closed'
            }
        }
        self.node._last_status_packet = packet
        self.mock_switch.get_message_type.return_value = ('event', 'Alert')
        self.mock_switch.get_data.side_effect = lambda *args: 'closed' if args[0] == 'state' else None

        self.node.updateData()

        self.mock_key0.send_command.assert_not_called()
        self.mock_key1.send_command.assert_not_called()


class TestStateReporting(TestUdiYoSwitchBase):
    """Tests driver updates and ISY reportCmd on switch state changes."""

    def setUp(self):
        self.node, self.poly, self.mock_switch = self.create_switch_node(model_name='YS5708')
        self.mock_switch.get_message_type.return_value = ('event', 'StatusChange')

    def test_switch_state_transition_reports_command(self):
        """Initial state sets baseline; subsequent state transitions report DON or DOF."""
        # Initial turn on sets baseline (no spurious DON)
        self.mock_switch.get_data.side_effect = lambda *args: 'open' if args[0] == 'state' else None
        self.node.updateData()
        self.assertEqual(self.node._last_reported_state, 'on')
        self.node.node.reportCmd.assert_not_called()

        # Transition to closed (off) reports DOF
        self.mock_switch.get_data.side_effect = lambda *args: 'closed' if args[0] == 'state' else None
        self.node.updateData()
        self.node.node.reportCmd.assert_called_with('DOF')
        self.assertEqual(self.node._last_reported_state, 'off')

        # Duplicate closed state should NOT report DOF again
        self.node.node.reportCmd.reset_mock()
        self.node.updateData()
        self.node.node.reportCmd.assert_not_called()

        # Transition back to open (on) reports DON
        self.mock_switch.get_data.side_effect = lambda *args: 'open' if args[0] == 'state' else None
        self.node.updateData()
        self.node.node.reportCmd.assert_called_with('DON')
        self.assertEqual(self.node._last_reported_state, 'on')

    def test_offline_reporting(self):
        """When device is offline, GV30 is set to 0 and GV20 is set to 2."""
        self.mock_switch.check_system_online.return_value = False
        with patch.object(self.node, 'my_setDriver') as mock_set_driver:
            self.node.updateData()
            mock_set_driver.assert_any_call('GV30', 0)
            mock_set_driver.assert_any_call('GV20', 2)


class TestSwitchCommands(TestUdiYoSwitchBase):
    """Tests ISY control commands dispatching to YoLinkSwitch API."""

    def setUp(self):
        self.node, self.poly, self.mock_switch = self.create_switch_node(model_name='YS5708')

    def test_don_command(self):
        self.node.set_switch_on()
        self.mock_switch.setState.assert_called_once_with('ON')

    def test_dof_command(self):
        self.node.set_switch_off()
        self.mock_switch.setState.assert_called_once_with('OFF')

    def test_switch_control_toggle(self):
        # When currently 'open' (on), toggle (value 2) turns OFF
        self.mock_switch.get_data.side_effect = lambda *args: 'open' if args[0] == 'state' else None
        self.node.switchControl({'value': 2})
        self.mock_switch.setState.assert_called_with('OFF')

        # When currently 'closed' (off), toggle (value 2) turns ON
        self.mock_switch.get_data.side_effect = lambda *args: 'closed' if args[0] == 'state' else None
        self.node.switchControl({'value': 2})
        self.mock_switch.setState.assert_called_with('ON')

    def test_update_command(self):
        self.node.update()
        self.mock_switch.refreshDevice.assert_called_once()


class TestSwitchStart(TestUdiYoSwitchBase):
    """Tests start() lifecycle and model-based LED attribute handling."""

    @patch('time.sleep', return_value=None)
    @patch('udiYoSwitchV4.YoLinkSwitch')
    def test_start_calls_get_attributes_for_standard_switch(self, mock_yolink_switch_cls, mock_sleep):
        mock_ys = MagicMock()
        mock_ys.check_system_online.return_value = True
        mock_yolink_switch_cls.return_value = mock_ys

        node, poly, _ = self.create_switch_node(model_name='YS5705')
        node.start()

        mock_ys.get_attributes.assert_called_once()
        self.assertEqual(node.model, 'YS5705')

    @patch('time.sleep', return_value=None)
    @patch('udiYoSwitchV4.YoLinkSwitch')
    def test_start_skips_get_attributes_for_relay_ys5706(self, mock_yolink_switch_cls, mock_sleep):
        mock_ys = MagicMock()
        mock_ys.check_system_online.return_value = True
        mock_yolink_switch_cls.return_value = mock_ys

        node, poly, _ = self.create_switch_node(model_name='YS5706')
        node.start()

        mock_ys.get_attributes.assert_not_called()
        self.assertEqual(node.model, 'YS5706')

    @patch('time.sleep', return_value=None)
    @patch('udiYoSwitchV4.YoLinkSwitch')
    def test_start_skips_get_attributes_for_relay_ys5716(self, mock_yolink_switch_cls, mock_sleep):
        mock_ys = MagicMock()
        mock_ys.check_system_online.return_value = True
        mock_yolink_switch_cls.return_value = mock_ys

        node, poly, _ = self.create_switch_node(model_name='YS5716')
        node.start()

        mock_ys.get_attributes.assert_not_called()
        self.assertEqual(node.model, 'YS5716')


class TestLedAttributeControl(TestUdiYoSwitchBase):
    """Tests SETATTRIB handling for both direct value and query.LEDCTRL payloads."""

    def test_switch_set_attributes_query_ledctrl_and_value(self):
        import udiNodeState
        node, _, mock_switch = self.create_switch_node(model_name='YS5708', address='sw_led')
        with patch.object(node, 'my_setDriver') as mock_drv:
            node.set_attributes({'address': 'sw_led', 'cmd': 'SETATTRIB', 'query': {'LEDCTRL.uom25': '0'}})
            mock_switch.set_attributes.assert_called_once_with({'led': {'status': 'off'}})
            mock_drv.assert_any_call('GV9', 0)
            self.assertEqual(udiNodeState.load_node_state(node)['params']['led_status'], 0)

            mock_switch.reset_mock()
            node.set_attributes({'value': '1'})
            mock_switch.set_attributes.assert_called_once_with({'led': {'status': 'on'}})
            mock_drv.assert_any_call('GV9', 1)
            self.assertEqual(udiNodeState.load_node_state(node)['params']['led_status'], 1)

    def test_switch_set_attributes_empty_query_does_not_raise(self):
        node, _, mock_switch = self.create_switch_node(model_name='YS5708', address='sw_led_empty')
        node.set_attributes({'cmd': 'SETATTRIB', 'query': {}})
        mock_switch.set_attributes.assert_not_called()

    def test_dimmer_set_attributes_query_ledctrl(self):
        from udiYoDimmerV4 import udiYoDimmer

        dimmer = udiYoDimmer.__new__(udiYoDimmer)
        dimmer.address = 'dim_led'
        dimmer.yoDimmer = MagicMock()
        dimmer.set_attributes({'cmd': 'SETATTRIB', 'query': {'LEDCTRL.uom25': '1'}})
        dimmer.yoDimmer.set_attributes.assert_called_once_with({'led': {'status': 'on'}})


class TestSwitchCapabilitiesAndRetainUI(TestUdiYoSwitchBase):
    """Tests capability-filtered switch profiles and GV10/SETRETAIN UI controls."""

    def test_capability_filtered_nodedefs_and_drivers(self):
        # Standard AC switch (YS5708): LED + Retain State, NO power alerts (GV3-GV8), NO BATLVL
        n_std, _, _ = self.create_switch_node(model_name='YS5708', address='sw_ys5708')
        self.assertEqual(n_std.id, 'YOSWITCH')
        std_drv = {d['driver'] for d in n_std.drivers}
        self.assertEqual(std_drv, {'ST', 'GV0', 'GV1', 'GV2', 'GV9', 'GV10', 'GV20', 'GV30', 'TIME'})

        # Power switch (YS5716): power alerts + Watt/Energy + Retain State, NO LED (GV9), NO BATLVL
        n_pwr, _, mock_pwr = self.create_switch_node(model_name='YS5716', address='sw_ys5716')
        self.assertEqual(n_pwr.id, 'YOSWITCHPWR')
        pwr_drv = {d['driver'] for d in n_pwr.drivers}
        self.assertEqual(
            pwr_drv,
            {'ST', 'GV0', 'GV1', 'GV2', 'GV3', 'GV4', 'GV5', 'GV6', 'GV7', 'GV8', 'GV10', 'GV20', 'GV30', 'TIME'},
        )
        mock_pwr.get_message_type.return_value = ('event', 'Report')
        mock_pwr.check_system_online.return_value = True
        mock_pwr.suspended = False
        mock_pwr.get_report_time.return_value = 1700000000
        mock_pwr.get_data.return_value = None
        with patch.object(n_pwr, 'my_setDriver') as mock_setdrv:
            n_pwr.updateData()
            gv9_calls = [c for c in mock_setdrv.call_args_list if c.args and c.args[0] == 'GV9']
            self.assertEqual(gv9_calls, [])
        n_pwr.update()
        mock_pwr.get_attributes.assert_not_called()

        # Battery switch (YS5709): BATLVL + LED + Retain State, NO power alerts
        n_bat, _, _ = self.create_switch_node(model_name='YS5709', address='sw_ys5709')
        self.assertEqual(n_bat.id, 'YOSWITCHBAT')
        bat_drv = {d['driver'] for d in n_bat.drivers}
        self.assertEqual(bat_drv, {'ST', 'GV0', 'GV1', 'GV2', 'BATLVL', 'GV9', 'GV10', 'GV20', 'GV30', 'TIME'})

        # In-wall relay (YS5706): YOSWITCHNOLED, NO LED (GV9), NO power alerts, NO BATLVL
        n_noled, _, mock_noled = self.create_switch_node(model_name='YS5706', address='sw_ys5706')
        self.assertEqual(n_noled.id, 'YOSWITCHNOLED')
        noled_drv = {d['driver'] for d in n_noled.drivers}
        self.assertEqual(noled_drv, {'ST', 'GV0', 'GV1', 'GV2', 'GV10', 'GV20', 'GV30', 'TIME'})
        n_noled.set_attributes({'value': '1'})
        mock_noled.set_attributes.assert_not_called()

    def test_set_retain_mode_command_and_persistence(self):
        import tempfile
        import udiNodeState

        with tempfile.TemporaryDirectory() as tmpdir, patch.object(udiNodeState, 'STATE_DIR', tmpdir):
            shared_cd = {}
            node, poly, _ = self.create_switch_node(model_name='YS5708', address='sw_retui')
            poly.customData = shared_cd
            node.last_state = 'on'

            with patch.object(node, 'my_setDriver') as mock_drv:
                node.set_retain_mode({'cmd': 'SETRETAIN', 'query': {'RETAINMODE.uom25': '4'}})
                mock_drv.assert_any_call('GV10', 4, 25, force=True)
                self.assertEqual(node.get_node_retain_mode(), 'all')
                self.assertEqual(udiNodeState.load_node_state(node)['state']['power'], 'on')

                node.set_retain_mode({'cmd': 'SETRETAIN', 'value': '0'})
                mock_drv.assert_any_call('GV10', 0, 25, force=True)
                self.assertEqual(node.get_node_retain_mode(), 'off')

                node.update()
                mock_drv.assert_any_call('GV10', 0, 25, force=True)

    def test_refresh_retain_driver_and_updateData_syncs_gv10(self):
        node, _, mock_switch = self.create_switch_node(model_name='YS5708', address='sw_sync_gv10')
        with patch.object(node, 'my_setDriver') as mock_drv:
            node.refresh_retain_driver()
            mock_drv.assert_called_once_with('GV10', 1, 25, force=True)

            mock_drv.reset_mock()
            mock_switch.get_message_type.return_value = ('event', 'Report')
            mock_switch.check_system_online.return_value = True
            mock_switch.suspended = False
            mock_switch.get_report_time.return_value = 1700000000
            mock_switch.get_data.return_value = None
            node.updateData()
            mock_drv.assert_any_call('GV10', 1, 25, force=False)

    def test_dynamic_profile_data_switch_definitions(self):
        from dynamic_profile_data import DYNAMIC_EDITORS, DYNAMIC_NODEDEFS

        editors = {e['id']: e for e in DYNAMIC_EDITORS}
        self.assertIn('RETAINMODE', editors)
        self.assertEqual(editors['RETAINMODE']['ranges'][0]['subset'], '0,1,2,3,4')

        nodedefs = {n['id']: n for n in DYNAMIC_NODEDEFS}
        for nid in ('YOSWITCH', 'YOSWITCHPWR', 'YOSWITCHBAT', 'YOSWITCHNOLED'):
            self.assertIn(nid, nodedefs)
            props = {p['id'] for p in nodedefs[nid]['properties']}
            accepts = {c['id'] for c in nodedefs[nid]['cmds']['accepts']}
            self.assertIn('GV10', props)
            self.assertIn('SETRETAIN', accepts)

        std_props = {p['id'] for p in nodedefs['YOSWITCH']['properties']}
        for pwr_only in ('GV3', 'GV4', 'GV5', 'GV6', 'GV7', 'GV8', 'BATLVL'):
            self.assertNotIn(pwr_only, std_props)

        pwr_props = {p['id'] for p in nodedefs['YOSWITCHPWR']['properties']}
        pwr_accepts = {c['id'] for c in nodedefs['YOSWITCHPWR']['cmds']['accepts']}
        self.assertNotIn('GV9', pwr_props)
        self.assertNotIn('SETATTRIB', pwr_accepts)

        noled_props = {p['id'] for p in nodedefs['YOSWITCHNOLED']['properties']}
        noled_accepts = {c['id'] for c in nodedefs['YOSWITCHNOLED']['cmds']['accepts']}
        self.assertNotIn('GV9', noled_props)
        self.assertNotIn('SETATTRIB', noled_accepts)


if __name__ == '__main__':
    unittest.main()
