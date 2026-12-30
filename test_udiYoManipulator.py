#!/usr/bin/env python3
"""Unit tests for Manipulator and sibling single-parameter command handlers."""

import unittest
from unittest.mock import MagicMock

from udiYolinkLib import extract_command_param
from udiYoManipulatorV4 import udiYoManipulator
from udiYoOutletV4 import udiYoOutlet
from udiYoSwitchV4 import udiYoSwitch
from udiYoDimmerV4 import udiYoDimmer
from udiYoSirenV4 import udiYoSiren
from udiYoLock_V4 import udiYoLock, udiYoLockV2


class TestExtractCommandParam(unittest.TestCase):
    def test_prefers_direct_value(self):
        self.assertEqual(extract_command_param({'value': '1', 'query': {'MANCTRL.uom25': '0'}}, ('MANCTRL',)), '1')

    def test_extracts_named_query_with_and_without_uom(self):
        self.assertEqual(extract_command_param({'value': None, 'query': {'MANCTRL.uom25': '1'}}, ('MANCTRL',)), '1')
        self.assertEqual(extract_command_param({'query': {'manctrl': '0'}}, ('MANCTRL',)), '0')

    def test_extracts_single_query_entry_fallback(self):
        self.assertEqual(extract_command_param({'query': {'OTHER.uom25': '5'}}), '5')

    def test_returns_none_when_missing_or_ambiguous(self):
        self.assertIsNone(extract_command_param(None))
        self.assertIsNone(extract_command_param({'value': None}))
        self.assertIsNone(extract_command_param({'query': {'a': '1', 'b': '2'}}, ('c',)))
        self.assertIsNone(extract_command_param({'query': {'ondelay': '2'}}, ('offdelay',), allow_single_fallback=False))


class TestManipulatorAndSiblingCommands(unittest.TestCase):
    def _make_manipulator(self):
        node = udiYoManipulator.__new__(udiYoManipulator)
        node.yoManipulator = MagicMock()
        node.onDelay = 0
        node.offDelay = 0
        node.my_setDriver = MagicMock()
        node.persist_state = MagicMock()
        return node

    def test_manipulator_control_direct_and_query_params(self):
        node = self._make_manipulator()
        node.manipuControl({'value': '1'})
        node.manipuControl({'value': '0'})
        node.manipuControl({'value': None, 'query': {'MANCTRL.uom25': '1'}})
        node.manipuControl({'query': {'MANCTRL': '0'}})
        node.manipuControl({'value': None})
        node.manipuControl({'value': 'bad'})

        self.assertEqual(
            [c.args[0] for c in node.yoManipulator.setState.call_args_list],
            ['open', 'closed', 'open', 'closed'],
        )

    def test_manipulator_program_delays_with_and_without_uom(self):
        node = self._make_manipulator()
        node.program_delays({'query': {'ondelay.uom44': '5', 'offdelay.uom44': '10'}})
        self.assertEqual(node.onDelay, 5)
        self.assertEqual(node.offDelay, 10)
        node.yoManipulator.setDelayList.assert_called_with([{'on': 5, 'off': 10}])

        node.program_delays({'query': {'ondelay': '2', 'offdelay': '3'}})
        self.assertEqual(node.onDelay, 2)
        self.assertEqual(node.offDelay, 3)
        node.yoManipulator.setDelayList.assert_called_with([{'on': 2, 'off': 3}])

        # Missing parameter must not raise or call setDelayList again
        node.yoManipulator.setDelayList.reset_mock()
        node.program_delays({'query': {'ondelay': '2'}})
        node.yoManipulator.setDelayList.assert_not_called()

    def test_outlet_control_direct_and_query_params(self):
        node = udiYoOutlet.__new__(udiYoOutlet)
        node.yoOutlet = MagicMock()
        node.onDelay = 0
        node.offDelay = 0
        node.my_setDriver = MagicMock()
        node.persist_state = MagicMock()

        node.outletControl({'value': '1'})
        node.outletControl({'query': {'SWCTRL.uom25': '0'}})
        node.outletControl({'value': None})
        self.assertEqual([c.args[0] for c in node.yoOutlet.setState.call_args_list], ['open', 'closed'])

    def test_switch_control_direct_and_query_params(self):
        node = udiYoSwitch.__new__(udiYoSwitch)
        node.yoSwitch = MagicMock()
        node.onDelay = 0
        node.offDelay = 0
        node.persist_state = MagicMock()

        node.switchControl({'value': '1'})
        node.switchControl({'query': {'SWCTRL.uom25': '0'}})
        node.switchControl({'value': None})
        self.assertEqual([c.args[0] for c in node.yoSwitch.setState.call_args_list], ['ON', 'OFF'])

    def test_dimmer_switch_control_direct_and_query_params(self):
        node = udiYoDimmer.__new__(udiYoDimmer)
        node.yoDimmer = MagicMock()
        node.onDelay = 0
        node.offDelay = 0
        node.persist_state = MagicMock()

        node.switchControl({'value': '1'})
        node.switchControl({'query': {'SWCTRL.uom25': '0'}})
        node.switchControl({'value': None})
        self.assertEqual([c.args[0] for c in node.yoDimmer.setState.call_args_list], ['ON', 'OFF'])

    def test_siren_control_direct_and_query_params(self):
        node = udiYoSiren.__new__(udiYoSiren)
        node.yoSiren = MagicMock()
        node.sirenState = 0
        node.persist_state = MagicMock()

        node.sirenControl({'value': '1'})
        node.sirenControl({'query': {'SIRENCTRL.uom25': '0'}})
        node.sirenControl({'value': None})
        self.assertEqual([c.args[0] for c in node.yoSiren.setState.call_args_list], ['on', 'off'])

    def test_lock_control_direct_and_query_params(self):
        for cls in (udiYoLock, udiYoLockV2):
            with self.subTest(cls=cls.__name__):
                node = cls.__new__(cls)
                node.yoLock = MagicMock()
                node.persist_state = MagicMock()

                node.lockControl({'value': '1'})
                node.lockControl({'query': {'LOCK.uom25': '0'}})
                node.lockControl({'query': {'LOCKCTRL.uom25': '1'}})
                node.lockControl({'value': None})
                self.assertEqual(
                    [c.args[0] for c in node.yoLock.setState.call_args_list],
                    ['LOCK', 'UNLOCK', 'LOCK'],
                )


if __name__ == '__main__':
    unittest.main()
