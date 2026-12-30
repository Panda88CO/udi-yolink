#!/usr/bin/env python3
"""
Polyglot TEST v3 node server 


MIT License
"""

import importlib

try:
    udi_interface = importlib.import_module('udi_interface')
except ImportError:
    from udi_interface_fallback import udi_interface

logging = udi_interface.LOGGER
Custom = udi_interface.Custom

#import udi_interface
#import sys
import time
import threading
from yolinkSwitchV3 import YoLinkSwitch
from udiYoSmartRemoterV4 import udiRemoteKey
from udiYoSchedule import udiYoSchedule
from udiYolinkLib import extract_command_param

class udiYoSwitch(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, prep_schedule,
        state2ISY, bool2ISY, activate_schedule, update_schedule_data,
        node_queue, wait_for_node_done, mask2key, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, load_node_state, save_node_state,
        get_node_retain_mode, set_node_retain_mode, retain_mode_to_int,
        int_to_retain_mode, restore_node_drivers,
    )
    id = 'YOSWITCH'

    _SWITCH_DRIVER_MAP = {
        'ST': {
            'section': 'state',
            'key': 'power',
            'uom': 25,
            'transform': lambda v: 'on' if int(v) == 1 else ('off' if int(v) == 0 else None),
        },
        'GV0': {
            'section': 'state',
            'key': 'power',
            'uom': 25,
            'transform': lambda v: 'on' if int(v) == 1 else ('off' if int(v) == 0 else None),
        },
        'GV1': {
            'section': 'params',
            'key': 'on_delay',
            'uom': 57,
            'transform': lambda v: max(0, int(round(float(v) / 60.0))),
        },
        'GV2': {
            'section': 'params',
            'key': 'off_delay',
            'uom': 57,
            'transform': lambda v: max(0, int(round(float(v) / 60.0))),
        },
        'GV9': {
            'section': 'params',
            'key': 'led_status',
            'uom': 25,
            'transform': lambda v: int(v) if int(v) in (0, 1) else None,
        },
    }

    drivers = [
            {'driver': 'ST', 'value': 99, 'uom': 25, 'name': 'Switch State'},        
            {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Switch State (Legacy)'},
            {'driver': 'GV1', 'value': 0, 'uom': 57, 'name': 'On Delay (min)'}, 
            {'driver': 'GV2', 'value': 0, 'uom': 57, 'name': 'Off Delay (min)'}, 
            {'driver': 'GV9', 'value': 99, 'uom': 25, 'name': 'Led State'},
            {'driver': 'GV10', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},                          
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            {'driver': 'TIME', 'value' :0, 'uom': 151, 'name': 'Last device update'},        
            ]


    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        logging.debug('udiYoSwitchSec INIT- {}'.format(deviceInfo['name']))
        self.poly = polyglot    
        self.devInfo =  deviceInfo   
        self.yoAccess = yoAccess
        self.address = address
        self.name = name
        self.yoSwitch = None
        self.node_ready = False
        self.configDone = False
        self.system_ready=False
        self._update_lock = threading.Lock()
        self.timer_cleared = True
        self.n_queue = [] 
        self.last_state = ''
        self._last_reported_state = None
        self._last_processed_press_signature = None
        self._last_status_packet = None
        self.timer_update = 5
        self.timer_expires = 0
        self.onDelay = 0
        self.offDelay = 0
        self._led_state = None
        self._retained_state = {}
        self._was_offline = False
        self._last_active_restore_ts = 0.0
        self._restoring_state = False
        self.scheduleSupport = True
        self.schedule_selected = 0
        self.keys = {}
        self.support_power = False
        self.support_battery = False
        self.nbr_keys = 0
        self.max_remote_keys = 0
        self.model = str(self.devInfo.get('modelName', ''))[:6]
        self.support_led = self.model not in ['YS5706', 'YS5716']
        if self.model in ['YS5716']:
            self.meas_support = ['pwr']
            self.support_power = True
            self.id = 'YOSWITCHPWR'
            self.drivers = [
                {'driver': 'ST', 'value': 99, 'uom': 25, 'name': 'Switch State'},
                {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Switch State (Legacy)'},
                {'driver': 'GV1', 'value': 0, 'uom': 57, 'name': 'On Delay (min)'},
                {'driver': 'GV2', 'value': 0, 'uom': 57, 'name': 'Off Delay (min)'},
                {'driver': 'GV3', 'value': 0, 'uom': 73, 'name': 'Watt'},
                {'driver': 'GV4', 'value': 0, 'uom': 119, 'name': 'Energy'},
                {'driver': 'GV5', 'value': 99, 'uom': 25, 'name': 'Overload Alert'},
                {'driver': 'GV6', 'value': 99, 'uom': 25, 'name': 'High Load Alert'},
                {'driver': 'GV7', 'value': 99, 'uom': 25, 'name': 'Low Load Alert'},
                {'driver': 'GV8', 'value': 99, 'uom': 25, 'name': 'High Temperature Alert'},
                {'driver': 'GV10', 'value': 1, 'uom': 25, 'name': 'Retain State'},
                {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},
                {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
                {'driver': 'TIME', 'value': 0, 'uom': 151, 'name': 'Last device update'},
            ]
        elif self.model in ['YS5709']:
            self.id = 'YOSWITCHBAT'
            self.support_battery = True
            self.meas_support = []
            self.drivers = [
                {'driver': 'ST', 'value': 99, 'uom': 25, 'name': 'Switch State'},
                {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Switch State (Legacy)'},
                {'driver': 'GV1', 'value': 0, 'uom': 57, 'name': 'On Delay (min)'},
                {'driver': 'GV2', 'value': 0, 'uom': 57, 'name': 'Off Delay (min)'},
                {'driver': 'BATLVL', 'value': 99, 'uom': 25, 'name': 'Battery Level'},
                {'driver': 'GV9', 'value': 99, 'uom': 25, 'name': 'Led State'},
                {'driver': 'GV10', 'value': 1, 'uom': 25, 'name': 'Retain State'},
                {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},
                {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
                {'driver': 'TIME', 'value': 0, 'uom': 151, 'name': 'Last device update'},
            ]
        elif self.model in ['YS5706']:
            self.id = 'YOSWITCHNOLED'
            self.meas_support = []
            self.drivers = [
                {'driver': 'ST', 'value': 99, 'uom': 25, 'name': 'Switch State'},
                {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Switch State (Legacy)'},
                {'driver': 'GV1', 'value': 0, 'uom': 57, 'name': 'On Delay (min)'},
                {'driver': 'GV2', 'value': 0, 'uom': 57, 'name': 'Off Delay (min)'},
                {'driver': 'GV10', 'value': 1, 'uom': 25, 'name': 'Retain State'},
                {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},
                {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
                {'driver': 'TIME', 'value': 0, 'uom': 151, 'name': 'Last device update'},
            ]
        else:
            self.id = 'YOSWITCH'
            self.meas_support = []
            self.drivers = [dict(d) for d in type(self).drivers]
        if self.model in ['YS5708', 'YS5709']:
            self.max_remote_keys = 8
            self.nbr_keys = 2

        #self.Parameters = Custom(polyglot, 'customparams')
        # subscribe to the events we want
        #polyglot.subscribe(polyglot.CUSTOMPARAMS, self.parameterHandler)
        #polyglot.subscribe(polyglot.POLL, self.poll)
        self.poly.subscribe(self.poly.START, self.start, self.address)
        self.poly.subscribe(self.poly.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.poly.subscribe(self.poly.CONFIGDONE, self.configDoneHandler)
               

        # start processing events and create add our controller node
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()
        self.node = self.poly.getNode(address)
        self._load_and_restore_retained_state()
        self.adr_list = []
        self.adr_list.append(address)
        self.node_ready = True
        
            


    def start(self):
        logging.info('start - udiYoSwitch')
        while not self.node_ready or not self.configDone:
            time.sleep(0.5)
        # Create schedule node before device online check

        self.yoSwitch  = YoLinkSwitch(self.yoAccess, self.devInfo, self.updateStatus)
        time.sleep(3)
        self.yoSwitch.initNode()
        time.sleep(1)
        tries = 1
        while not self.yoSwitch.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        time.sleep(2)
        if self.yoSwitch.check_system_online():
            self.clear_offline_notice()
            if self.support_led:
                self.yoSwitch.get_attributes()
            self.yoSwitch.delayTimerCallback(self.updateDelayCountdown, self.timer_update)
            self._apply_retained_state(reason='startup')
        else:
            logging.warning(f'Device {self.name} is offline at start')
            self._was_offline = True
            self.set_offline_notice()
            self.my_setDriver('GV30', 0)
            if not self._has_retained_power_state():
                self.my_setDriver('ST', 0)
            self.my_setDriver('GV20', 2)
        self.refresh_retain_driver(force=True)
        time.sleep(1)
        for key in range(0, self.nbr_keys):
            logging.debug(' {}'.format(key))
            k_address = self.address[4:14] + 'key' + str(key)
            k_address = self.poly.getValidAddress(str(k_address))
            k_name = str(self.name) + ' key' + str(key + 1)
            k_name = self.poly.getValidName(str(k_name))
            self.keys[key] = udiRemoteKey(self.poly, self.address, k_address, k_name, key)
            self.adr_list.append(k_address)
            logging.debug('Waiting for node to complete{}'.format(self.adr_list))
            #self.wait_for_node_done()
        if self.nbr_keys > 0:
            self._capture_press_baseline(self.yoSwitch)
        self.start_done()

    def create_schedule_nodes(self):
        sch_address = self.address[4:14] + '_SCH'
        sch_address = self.poly.getValidAddress(sch_address)
        self.schedule = udiYoSchedule(self.poly, self.address, sch_address, 'Schedules', self.yoAccess, self.devInfo)
        self.adr_list.append(sch_address)
        return [sch_address]

    def updateDelayCountdown (self, timeRemaining ) :
        logging.debug('updateDelayCountdown {}'.format(timeRemaining))
        max_delay = 0
        for delayInfo in range(0, len(timeRemaining)):
            if 'ch' in timeRemaining[delayInfo]:
                if timeRemaining[delayInfo]['ch'] == 1:
                    if 'on' in timeRemaining[delayInfo]:
                        self.my_setDriver('GV1', timeRemaining[delayInfo]['on'] )
                        if max_delay < timeRemaining[delayInfo]['on']:
                            max_delay = timeRemaining[delayInfo]['on']
                    if 'off' in timeRemaining[delayInfo]:
                        self.my_setDriver('GV2', timeRemaining[delayInfo]['off'] )
                        if max_delay < timeRemaining[delayInfo]['off']:
                            max_delay = timeRemaining[delayInfo]['off']
        self.timer_expires = time.time()+max_delay
      

    def stop (self):
        logging.info('Stop udiYoSwitch')
        self.persist_state(force=True)
        self.my_setDriver('GV30', 0)
        switch = self.yoSwitch
        if switch is not None:
            switch.shut_down()
        #if self.node:
        #    self.poly.delNode(self.node.address)

    def _normalize_led_state(self, led_raw):
        if isinstance(led_raw, str):
            val_l = led_raw.strip().lower()
            if val_l == 'on':
                return 1
            if val_l == 'off':
                return 0
        elif isinstance(led_raw, bool):
            return 1 if led_raw else 0
        elif isinstance(led_raw, int) and led_raw in (0, 1):
            return led_raw
        return None

    def _has_retained_power_state(self):
        if self.get_node_retain_mode() == 'off':
            return False
        state = self._retained_state.get('state', {}) if isinstance(self._retained_state, dict) else {}
        return state.get('power') in ('on', 'off')

    def refresh_retain_driver(self, force=True):
        """Report GV10 retain mode to IoX/eisy-ui with UOM 25."""
        mode = self.get_node_retain_mode()
        self.my_setDriver('GV10', self.retain_mode_to_int(mode), 25, force=force)

    def _load_and_restore_retained_state(self):
        record = self.load_node_state(driver_map=self._SWITCH_DRIVER_MAP)
        self._retained_state = record if isinstance(record, dict) else {}
        self.refresh_retain_driver(force=True)
        if self.get_node_retain_mode() == 'off':
            return

        params = self._retained_state.get('params', {})
        if isinstance(params.get('on_delay'), int) and params['on_delay'] >= 0:
            self.onDelay = params['on_delay']
        if isinstance(params.get('off_delay'), int) and params['off_delay'] >= 0:
            self.offDelay = params['off_delay']
        if self.support_led and isinstance(params.get('led_status'), int) and params['led_status'] in (0, 1):
            self._led_state = params['led_status']

        state = self._retained_state.get('state', {})
        if state.get('power') in ('on', 'off'):
            # Keep _last_reported_state unset so first live packet still sets baseline cleanly.
            self.last_state = state['power']

        allowed = ('ST', 'GV0', 'GV1', 'GV2', 'GV9') if self.support_led else ('ST', 'GV0', 'GV1', 'GV2')
        self.restore_node_drivers(self._retained_state, allowed_drivers=allowed)

    def persist_state(self, power=None, on_delay=None, off_delay=None, led_status=None, force=False):
        if self.get_node_retain_mode() == 'off':
            return False

        norm_power = self._normalize_binary_state(power) if power is not None else self._normalize_binary_state(self.last_state)
        on_delay_val = on_delay if isinstance(on_delay, int) and on_delay >= 0 else (self.onDelay if isinstance(self.onDelay, int) and self.onDelay >= 0 else None)
        off_delay_val = off_delay if isinstance(off_delay, int) and off_delay >= 0 else (self.offDelay if isinstance(self.offDelay, int) and self.offDelay >= 0 else None)
        led_val = led_status if isinstance(led_status, int) and led_status in (0, 1) else (self._led_state if isinstance(self._led_state, int) and self._led_state in (0, 1) else None)

        state_payload = {}
        params_payload = {}
        drivers_payload = {}

        if norm_power in ('on', 'off'):
            state_payload['power'] = norm_power
            st_val = 1 if norm_power == 'on' else 0
            drivers_payload['ST'] = {'value': st_val, 'uom': 25}
            drivers_payload['GV0'] = {'value': st_val, 'uom': 25}

        if on_delay_val is not None:
            params_payload['on_delay'] = on_delay_val
            drivers_payload['GV1'] = {'value': on_delay_val * 60, 'uom': 57}

        if off_delay_val is not None:
            params_payload['off_delay'] = off_delay_val
            drivers_payload['GV2'] = {'value': off_delay_val * 60, 'uom': 57}

        if self.support_led and led_val is not None:
            params_payload['led_status'] = led_val
            drivers_payload['GV9'] = {'value': led_val, 'uom': 25}

        saved = self.save_node_state(
            state=state_payload,
            params=params_payload,
            drivers=drivers_payload,
            merge=True,
            force=force,
        )
        cached = getattr(self, '_retained_state_record', None)
        if isinstance(cached, dict):
            self._retained_state = cached
        return saved

    def _apply_retained_state(self, reason='startup'):
        mode = self.get_node_retain_mode()
        if mode not in ('params', 'state', 'all'):
            return False
        if reason in ('reconnect', 'power_restore') and (time.time() - self._last_active_restore_ts) < 30.0:
            return False

        switch = self._get_switch('_apply_retained_state')
        if switch is None or not switch.check_system_online():
            return False

        retained = self._retained_state if isinstance(self._retained_state, dict) else {}
        params = retained.get('params', {})
        state = retained.get('state', {})
        reconciled = []

        self._restoring_state = True
        try:
            if mode in ('params', 'all'):
                target_led = params.get('led_status')
                if isinstance(target_led, int) and target_led in (0, 1) and self.support_led:
                    live_led = self._normalize_led_state(switch.get_data('status', 'led'))
                    if live_led != target_led:
                        switch.set_attributes({'led': {'status': 'on' if target_led == 1 else 'off'}})
                        reconciled.append(f'led={target_led}')

            if mode in ('state', 'all'):
                target_power = state.get('power')
                if target_power in ('on', 'off'):
                    live_power = self._normalize_binary_state(switch.get_data('state'))
                    if live_power != target_power:
                        switch.setState('ON' if target_power == 'on' else 'OFF')
                        reconciled.append(f'power={target_power}')

            if reconciled:
                self._last_active_restore_ts = time.time()
                logging.info(
                    'udiYoSwitch (%s) active restore (%s, mode=%s): %s',
                    self.address,
                    reason,
                    mode,
                    ', '.join(reconciled),
                )
        finally:
            self._restoring_state = False

        return bool(reconciled)

    def _get_switch(self, caller):
        if self.yoSwitch is None:
            logging.warning(f'udiYoSwitch - {caller} skipped; switch not initialized yet')
            return None
        return self.yoSwitch

    def _normalize_binary_state(self, state):
        if not isinstance(state, str):
            return None
        state_l = state.lower()
        if state_l in ['on', 'open']:
            return 'on'
        if state_l in ['off', 'closed', 'close']:
            return 'off'
        return None

    def _report_binary_state_change(self, state):
        normalized_state = self._normalize_binary_state(state)
        if normalized_state is None:
            return
        if self._last_reported_state is None:
            self._last_reported_state = normalized_state
            return
        if self._last_reported_state == normalized_state:
            return
        if normalized_state == 'on':
            self.node.reportCmd('DON')
        else:
            self.node.reportCmd('DOF')
        self._last_reported_state = normalized_state
            
    def checkOnline(self):
        # Guard: defer if initialization not complete
        if not self.node_ready or not self.configDone:
            return
        switch = self._get_switch('checkOnline')
        if switch is None:
            return
        switch.refreshDevice() 
    
    
    def checkDataUpdate(self):
        # Guard: defer if initialization not complete
        if not self.node_ready or not self.configDone:
            return
        switch = self._get_switch('checkDataUpdate')
        if switch is None:
            return
        if switch.data_updated():
                self.updateData()

 
    def updateData(self):
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            switch = self._get_switch('updateData')
            if switch is None:
                return
            message_info = switch.get_message_type()
            if not isinstance(message_info, tuple) or len(message_info) != 2:
                return
            message_type = message_info[0]
            message_action = message_info[1]
            if message_action in ['getSchedules', 'setSchedules']:
                if self.schedule is not None:
                    self.schedule.update_schedule_data(source_device=switch)
            else:            
                
                logging.debug('updateData - message type: {}'.format(message_type))
                unix_time = switch.get_report_time('reportAt')
                self.my_setDriver('TIME', unix_time, 151)
                self.refresh_retain_driver(force=False)

                if switch.check_system_online():
                    recovered_from_offline = self._was_offline
                    reinit_event = (
                        (isinstance(message_action, str) and message_action.lower() == 'setinitstate')
                        or (getattr(switch, 'reinit_detected', False) is True)
                    )
                    if getattr(switch, 'reinit_detected', False) is True:
                        switch.reinit_detected = False

                    live_raw_power = self._normalize_binary_state(switch.get_data('state'))
                    live_raw_led = self._normalize_led_state(switch.get_data('status', 'led')) if self.support_led else None
                    is_report = (
                        message_type == 'event'
                        and isinstance(message_action, str)
                        and message_action.lower() == 'report'
                    )
                    brief_power_blink = False
                    if is_report and not recovered_from_offline and not reinit_event:
                        mode = self.get_node_retain_mode()
                        retained = self._retained_state if isinstance(self._retained_state, dict) else {}
                        retained_power = retained.get('state', {}).get('power')
                        retained_led = retained.get('params', {}).get('led_status')
                        report_power_mismatch = (
                            mode in ('state', 'all')
                            and retained_power in ('on', 'off')
                            and live_raw_power in ('on', 'off')
                            and live_raw_power != retained_power
                        )
                        report_led_mismatch = (
                            mode in ('params', 'all')
                            and isinstance(retained_led, int)
                            and retained_led in (0, 1)
                            and self.support_led
                            and live_raw_led in (0, 1)
                            and live_raw_led != retained_led
                        )
                        brief_power_blink = report_power_mismatch or report_led_mismatch

                    if recovered_from_offline:
                        self._was_offline = False
                        self._apply_retained_state(reason='reconnect')
                    elif reinit_event or brief_power_blink:
                        self._apply_retained_state(reason='power_restore')

                    skip_persist = (
                        self._restoring_state
                        or recovered_from_offline
                        or reinit_event
                        or brief_power_blink
                    )
                    self.my_setDriver('GV30', 1)                    
                    state = switch.get_data('state')
                    if not isinstance(state, str) and isinstance(self.last_state, str):
                        # Battery devices sometimes publish partial state payloads; keep last valid state.
                        state = self.last_state
                    if isinstance(state, str):
                        if state in ['on', 'ON', 'open', 'OPEN']:
                            self.my_setDriver('GV0', 1, type=message_type)
                            self.my_setDriver('ST', 1, type=message_type)
                        elif  state in ['off', 'OFF', 'closed', 'CLOSED', 'close', 'CLOSE' ]:
                            self.my_setDriver('GV0', 0, type=message_type)
                            self.my_setDriver('ST', 0, type=message_type)
                        self._report_binary_state_change(state)
                    else:
                         self.my_setDriver('GV0', None, type=message_type)
                         self.my_setDriver('ST', None, type=message_type)
                    if skip_persist and self._has_retained_power_state() and self.get_node_retain_mode() in ('state', 'all'):
                        self.last_state = self._retained_state['state']['power']
                    else:
                        self.last_state = state 

                    if self.support_battery:
                        battery = switch.get_data('battery')
                        if not isinstance(battery, (int, float)):
                            battery = switch.get_data('state', 'battery')
                        if isinstance(battery, (int, float)):
                            self.my_setDriver('BATLVL', int(round(battery)), type=message_type)

                    led_val = None
                    if self.support_led:
                        led_state = switch.get_data('status', 'led')
                        led_val = self._normalize_led_state(led_state)
                        if isinstance(led_state, str):
                            if led_state.lower() == 'on':
                                self.my_setDriver('GV9', 1, type=message_type)
                            else:
                                self.my_setDriver('GV9', 0, type=message_type)
                        else:
                            self.my_setDriver('GV9', None, type=message_type)
                        if led_val in (0, 1):
                            self._led_state = led_val

                    if self.support_power:      
                        powerW = switch.get_data('power')                      
                        if isinstance(powerW, (int, float)):
                            powerW = round(powerW/10,1) # reports 1/10W
                            self.my_setDriver('GV3', powerW, 73, type=message_type)

                        energyWh = switch.get_data('watt')  
                        if isinstance(energyWh, (int, float)):            
                            energyWh = round(energyWh/10,1) # reports 1/10Wh                    
                        self.my_setDriver('GV4', energyWh, 119, type=message_type)

                        self.my_setDriver('GV5', self.bool2ISY(switch.get_data('overload', 'alertType')), type=message_type)
                        self.my_setDriver('GV6', self.bool2ISY(switch.get_data('highload', 'alertType')), type=message_type)
                        self.my_setDriver('GV7', self.bool2ISY(switch.get_data('lowload', 'alertType')), type=message_type)
                        self.my_setDriver('GV8', self.bool2ISY(switch.get_data('highTemperature', 'alertType')), type=message_type)

                        #logging.debug('Timer info : {} '. format(time.time() - self.timer_expires))
                    if time.time() >= self.timer_expires - self.timer_update and self.timer_expires != 0:
                        self.my_setDriver('GV1', 0)
                        self.my_setDriver('GV2', 0)
                    if switch.suspended:
                        self.my_setDriver('GV20', 1)
                    else:
                        self.my_setDriver('GV20', 0)

                    live_power = self._normalize_binary_state(state)
                    if not skip_persist and (live_power is not None or led_val is not None):
                        self.persist_state(power=live_power, led_status=led_val)

                else:
                    self._was_offline = True
                    self.my_setDriver('GV30', 0)

                    self.my_setDriver('GV20', 2)

                if self.nbr_keys > 0:
                    press_info = self._get_press_info(switch)
                    if press_info is not None:
                        remote_key = press_info['remote_key']

                        # Ignore stale Switch.Report payload snapshots that can carry old keyMask/type.
                        if isinstance(message_action, str) and message_action.lower() == 'report':
                            logging.debug('Switch (%s) ignoring keyMask/type from Report packet', self.address)

                        # Only send command for non-report event messages.
                        elif message_type == 'event' and press_info['signature'] != self._last_processed_press_signature:
                            self.keys[remote_key].send_command(press_info['press_type'])
                            self._last_processed_press_signature = press_info['signature']

    def _extract_press_event(self, packet):
        if not isinstance(packet, dict):
            return None

        data = packet.get('data')
        if not isinstance(data, dict):
            return None

        event_data = data.get('event')
        if isinstance(event_data, dict):
            return event_data, packet.get('time'), packet.get('msgid')

        state_data = data.get('state')
        if isinstance(state_data, dict):
            event_data = state_data.get('event')
            if isinstance(event_data, dict):
                return event_data, packet.get('time'), packet.get('msgid')

        return None

    def _get_press_info(self, switch):
        signature_time = switch.lastUpdate() if switch is not None else None
        signature_msgid = None

        extracted = self._extract_press_event(self._last_status_packet)
        if extracted is not None:
            event_data, signature_time, signature_msgid = extracted
        else:
            event_data = switch.get_data('event')
            if not isinstance(event_data, dict):
                event_data = switch.get_data('event', 'state')
            if not isinstance(event_data, dict):
                event_data = {}

        key_mask = event_data.get('keyMask') if isinstance(event_data, dict) else None
        press_type = event_data.get('type') if isinstance(event_data, dict) else None

        if key_mask is None and switch is not None:
            key_mask = switch.get_data('keyMask', 'event')
        if press_type is None and switch is not None:
            press_type = switch.get_data('type', 'event')

        if not isinstance(key_mask, int) or key_mask <= 0 or not isinstance(press_type, str):
            return None

        remote_key = self.mask2key(key_mask)
        if not isinstance(remote_key, int) or remote_key not in self.keys:
            return None

        press = self.max_remote_keys if press_type == 'LongPress' else 0
        signature = (signature_time, signature_msgid, key_mask, press_type)
        return {
            'remote_key': remote_key,
            'press_type': press_type,
            'press': press,
            'signature': signature,
        }

    def _capture_press_baseline(self, switch):
        if switch is None:
            return
        press_info = self._get_press_info(switch)
        if press_info is not None:
            self._last_processed_press_signature = press_info['signature']

    def updateStatus(self, data):
        logging.info('updateStatus - Switch')
        if self.yoSwitch is not None:
            with self._update_lock:
                self._last_status_packet = data
                self.yoSwitch.updateStatus(data)
            self.updateData()
 
    def set_switch_on(self, command = None):
        logging.info('udiYoSwitch set_switch_on')  
        switch = self._get_switch('set_switch_on')
        if switch is None:
            return
        switch.setState('ON')
        self.last_state = 'on'
        self.persist_state(power='on')
        #self.my_setDriver('GV0',1 )
        #self.my_setDriver('ST',1 )
        #self.node.reportCmd('DON')

    def set_switch_off(self, command = None):
        logging.info('udiYoSwitch set_switch_off')  
        switch = self._get_switch('set_switch_off')
        if switch is None:
            return
        switch.setState('OFF')
        self.last_state = 'off'
        self.persist_state(power='off')
        #self.my_setDriver('GV0',0 )
        #self.my_setDriver('ST',0 )
        #self.node.reportCmd('DOF')

    def set_switch_fon(self, command = None):
        logging.info('udiYoSwitch set_switch_on')  
        switch = self._get_switch('set_switch_fon')
        if switch is None:
            return
        switch.setState('ON')
        self.last_state = 'on'
        self.persist_state(power='on')
        #self.my_setDriver('GV0',1 )
        #self.my_setDriver('ST',1 )
        #self.node.reportCmd('DFON')

    def set_switch_foff(self, command = None):
        logging.info('udiYoSwitch set_switch_off')  
        switch = self._get_switch('set_switch_foff')
        if switch is None:
            return
        switch.setState('OFF')
        self.last_state = 'off'
        self.persist_state(power='off')
        #self.my_setDriver('GV0',0 ) 
        #self.my_setDriver('ST',0 )
        #self.node.reportCmd('DFOF')


    def switchControl(self, command):
        logging.info('udiYoSwitch switchControl') 
        switch = self._get_switch('switchControl')
        if switch is None:
            return
        raw = extract_command_param(command, ('SWCTRL',))
        if raw is None:
            logging.warning(f'udiYoSwitch switchControl missing value in command: {command}')
            return
        try:
            ctrl = int(raw)
        except (ValueError, TypeError):
            logging.warning(f'udiYoSwitch switchControl invalid value {raw!r} in command: {command}')
            return
        if ctrl == 1:
            switch.setState('ON')
            self.last_state = 'on'
            self.persist_state(power='on')
            #self.my_setDriver('GV0',1 )
            #self.my_setDriver('ST',1 )
            #self.node.reportCmd('DON')
        elif ctrl == 0:
            switch.setState('OFF')
            self.last_state = 'off'
            self.persist_state(power='off')
            #self.my_setDriver('GV0',0 )
            #self.my_setDriver('ST',0 )
            #self.node.reportCmd('DOF')
        elif ctrl == 2: #toggle
            state = switch.get_data('state')
            if state == 'on' or state == 'open':
                switch.setState('OFF')
                self.last_state = 'off'
                self.persist_state(power='off')
                #self.my_setDriver('GV0',0 )
                #self.my_setDriver('ST',0 )
                #self.node.reportCmd('DOF')
            elif state == 'off' or state == 'closed':
                switch.setState('ON')
                self.last_state = 'on'
                self.persist_state(power='on')
                #self.my_setDriver('GV0',1 )
                #self.my_setDriver('ST',1 )
                #self.node.reportCmd('DON')
        elif ctrl == 5:
            logging.info('switchControl set Delays Executed: {} {}'.format(self.onDelay, self.offDelay))
            #self.yolink.setMultiOutDelay(self.port, self.onDelay, self.offDelay)
            self.my_setDriver('GV1', self.onDelay * 60)
            self.my_setDriver('GV2', self.offDelay * 60 )
            switch.setDelayList([{'on':self.onDelay, 'off':self.offDelay}]) 
            self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)

            #Unknown remains unknown
    

    def prepOnDelay(self, command ):
        
        self.onDelay =int(command.get('value'))
        logging.info('udiYoSwitch prepOnDelay {}'.format(self.onDelay))
        self.persist_state(on_delay=self.onDelay)
        #self.yoSwitch.setOnDelay(delay)
        #self.my_setDriver('GV1', delay*60)

    def prepOffDelay(self, command):

        self.offDelay =int(command.get('value'))
        logging.info('udiYoSwitch prepOffDelay {}'.format(self.offDelay))
        self.persist_state(off_delay=self.offDelay)
        #self.yoSwitch.setOffDelay(delay)
        #self.my_setDriver('GV2', delay*60)

    def program_delays(self, command):
        logging.info('udiYoOutlet program_delays {}'.format(command))
        switch = self._get_switch('program_delays')
        if switch is None:
            return
        query = command.get("query")
        self.onDelay = int(query.get("ondelay.uom44"))
        self.offDelay = int(query.get("offdelay.uom44"))
        self.my_setDriver('GV1', self.onDelay * 60)
        self.my_setDriver('GV2', self.offDelay * 60 )
        switch.setDelayList([{'on':self.onDelay, 'off':self.offDelay}]) 
        self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)

    def _extract_command_value(self, command, query_prefix):
        if not isinstance(command, dict):
            return None
        raw_val = command.get('value')
        if raw_val is None:
            query = command.get('query')
            if isinstance(query, dict):
                raw_val = query.get(f'{query_prefix}.uom25')
                if raw_val is None:
                    prefix_upper = query_prefix.upper()
                    for k, v in query.items():
                        if isinstance(k, str) and k.upper().startswith(prefix_upper):
                            raw_val = v
                            break
                if raw_val is None and query:
                    raw_val = next(iter(query.values()), None)
        return raw_val

    def set_retain_mode(self, command):
        logging.debug(f'set_retain_mode {command}')
        raw_val = self._extract_command_value(command, 'RETAINMODE')
        mode = self.int_to_retain_mode(raw_val)
        if mode is None:
            logging.error(f'udiYoSwitch set_retain_mode invalid value in command: {command}')
            return
        saved_mode = self.set_node_retain_mode(mode)
        if saved_mode is None:
            return
        cached = getattr(self, '_retained_state_record', None)
        if isinstance(cached, dict):
            self._retained_state = cached
        self.refresh_retain_driver(force=True)
        if saved_mode != 'off':
            self.persist_state(force=True)
        logging.info(f'udiYoSwitch ({self.address}) retain mode set to {saved_mode}')

    def set_attributes(self, command):
        logging.debug(f'set_attributes {command}')
        if not self.support_led or not isinstance(command, dict):
            return
        switch = self._get_switch('set_attributes')
        if switch is None:
            return
        raw_val = self._extract_command_value(command, 'LEDCTRL')
        try:
            led_state = int(raw_val)
        except (TypeError, ValueError):
            logging.error(f'udiYoSwitch set_attributes invalid LED value in command: {command}')
            return

        if isinstance(led_state, int) and led_state in [0,1]:
            logging.info('Set LED attribute to {}'.format(led_state))
            params = {}
            params['led'] ={}
            if led_state == 1:
                params['led']['status'] = 'on'
            else:
                params['led']['status'] = 'off'
            switch.set_attributes(params)
            self._led_state = led_state
            self.my_setDriver('GV9', led_state)
            self.persist_state(led_status=led_state)

    def update(self, command = None):
        logging.info('udiYoSwitch Update Status')
        self.refresh_retain_driver(force=True)
        switch = self._get_switch('update')
        if switch is None:
            return
        switch.refreshDevice()
        if self.support_led:
            switch.get_attributes()
        #self.yoSwitch.refreshSchedules()
        
    '''    
    def lookup_schedule(self, command):
        logging.info('udiYoSwitch lookup_schedule {}'.format(command))
        self.schedule_selected = int(command.get('value'))
        self.yoSwitch.refreshSchedules()

    
    def define_schedule(self, command):
        logging.info('udiYoSwitch define_schedule {}'.format(command))
        StartH = 25
        StartM = 0        
        StopH = 25
        StopM = 0      

        query = command.get("query")
        self.schedule_selected = int(query.get('index.uom25'))
        tmp = int(query.get('active.uom25'))
        self.activated = (tmp == 1)
        if 'startH.uom19' in query:
            StartH = int(query.get('startH.uom19'))
            StartM = int(query.get('startM.uom44'))

        if 'stopH.uom19' in query:
            StopH = int(query.get('stopH.uom19'))
            StopM = int(query.get('stopM.uom44'))
            
        binDays = int(query.get('bindays.uom25'))

        params = {}
        params['index'] = str(self.schedule_selected )
        params['isValid'] = self.activated 
        params['on'] = str(StartH)+':'+str(StartM)
        params['off'] = str(StopH)+':'+str(StopM)
        params['week'] = binDays
        self.yoSwitch.setSchedule(self.schedule_selected, params)
        
    def define_schedule(self, command):
        logging.info('udiYoSwitch define_schedule {}'.format(command))
        query = command.get("query")
        self.schedule_selected, params = self.prep_schedule(query)
        self.yoSwitch.setSchedule(self.schedule_selected, params)


    def control_schedule(self, command):
        logging.info('udiYoSwitch control_schedule {}'.format(command))       
        query = command.get("query")
        self.activated, self.schedule_selected = self.activate_schedule(query)
        self.yoSwitch.activateSchedule(self.schedule_selected, self.activated)
    '''  

    commands = {
                'UPDATE'        : update,
                'DON'           : set_switch_on,
                'DOF'           : set_switch_off,    
                'DFON'          : set_switch_fon,
                'DFOF'          : set_switch_foff,                         
                'SWCTRL'        : switchControl, 
                'DELAYCTRL'     : program_delays, 
                'SETATTRIB'     : set_attributes,
                'SETRETAIN'     : set_retain_mode,
                #'LOOKUPSCH'    : lookup_schedule,
                #'DEFINESCH'    : define_schedule,
                #'CTRLSCH'      : control_schedule,                
                }





