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

from os import truncate
import threading
#import udi_interface
#import sys
from sre_parse import State
import time

from yolinkDimmerV3 import YoLinkDim
from udiYoSchedule import udiYoSchedule
from udiYolinkLib import extract_command_param

class udiYoDimmer(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, save_cmd_struct,
        retrieve_cmd_struct, prep_schedule, activate_schedule,
        update_schedule_data, node_queue, wait_for_node_done, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, get_node_retain_mode, extract_command_value,
        init_retain_tracking, has_retained_driver, refresh_retain_driver,
        load_and_restore_retained_state, persist_state, set_retain_mode,
        apply_retained_state, handle_retained_recovery,
    )
    id = 'YODIMMER'

    _RETAIN_DRIVER_MAP = {
        'ST': {
            'section': 'state',
            'key': 'brightness',
            'uom': 51,
            'transform': lambda v: max(0, min(100, int(round(float(v))))),
        },
        'GV3': {
            'section': 'state',
            'key': 'brightness',
            'uom': 51,
            'transform': lambda v: max(0, min(100, int(round(float(v))))),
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
        'GV4': {
            'section': 'params',
            'key': 'dim_down',
            'uom': 51,
            'transform': lambda v: max(0, min(100, int(round(float(v))))),
        },
        'GV5': {
            'section': 'params',
            'key': 'dim_up',
            'uom': 51,
            'transform': lambda v: max(0, min(100, int(round(float(v))))),
        },
        'GV9': {
            'section': 'params',
            'key': 'led_status',
            'uom': 25,
            'transform': lambda v: int(v) if int(v) in (0, 1) else None,
        },
    }
    _RETAIN_LEGACY_KEYS = ('dim', 'dim_up', 'dim_down')

    drivers = [
            {'driver': 'ST', 'value': 0, 'uom': 51, 'name': 'Dim Setting'},
            {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Switch State'},
            {'driver': 'GV1', 'value': 0, 'uom': 57, 'name': 'On Delay'}, 
            {'driver': 'GV2', 'value': 0, 'uom': 57, 'name': 'Off Delay'}, 
            {'driver': 'GV3', 'value': 0, 'uom': 51, 'name': 'Light Level'},
            {'driver': 'GV4', 'value': 0, 'uom': 51, 'name': 'Light Down Level'},
            {'driver': 'GV5', 'value': 0, 'uom': 51, 'name': 'Light Up Level'},
            {'driver': 'GV9', 'value': 99, 'uom': 25, 'name': 'LED Status'},
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            #{'driver': 'GV13', 'value': 0, 'uom': 25}, #Schedule index/no
            #{'driver': 'GV14', 'value': 99, 'uom': 25}, # Active
            #{'driver': 'GV15', 'value': 99, 'uom': 25}, #start Hour
            #{'driver': 'GV16', 'value': 99, 'uom': 25}, #start Min
            #{'driver': 'GV21', 'value': 99, 'uom': 25}, #start sec             
            #{'driver': 'GV17', 'value': 99, 'uom': 25}, #stop Hour                                              
            #{'driver': 'GV18', 'value': 99, 'uom': 25}, #stop Min
            #{'driver': 'GV22', 'value': 99, 'uom': 25}, #start sec             
            #{'driver': 'GV19', 'value': 0, 'uom': 25}, #days
                 
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},            
            {'driver': 'TIME', 'value': 0, 'uom': 151, 'name': 'Last device update'},
            ]
    '''
       drivers = [
            'GV0' =  Dinner State
            'GV1' = OnDelay
            'GV2' = OffDelay
            'GV3' = Dimmer Brightness
            'GV4' = Dim down target
            'GV5' = Dim up target
            'ST' = Online/Connected
            'GV20' = Suspended state
            ]

    ''' 

    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        logging.debug('udiYoDimmer INIT- {}'.format(deviceInfo['name']))
        self.name = name
        self.devInfo =  deviceInfo   
        self.yoAccess = yoAccess
        self.yoDimmer = None
        self.node_ready = False
        self.configDone = False
        self.system_ready=False
        self._update_lock = threading.Lock()
        self.timer_cleared = True
        self.n_queue = [] # one queue for all
        self.last_state = ''
        self._last_reported_state = None
        self.timer_update = 5
        self.timer_expires = 0
        self.onDelay = 0
        self.offDelay = 0
        self._led_state = None
        self._brightness = None
        self._power_state = None
        self.init_retain_tracking()
        self.scheduleSupport = True
        self.schedule_selected = 0
        self.dim_setting = self.retrieve_cmd_struct()
        if self.dim_setting == {} or self.dim_setting is None:
            self.dim_setting = {}   
            self.dim_setting['dim'] = 50
            self.dim_setting['dim_up'] =  80
            self.dim_setting['dim_down'] = 20
            self.dim_setting['previous'] = self.dim_setting['dim']
            self.save_cmd_struct(self.dim_setting)
        self.dim_setting['previous'] = self.dim_setting['dim']
        logging.debug(f'Initial dim_setting {self.dim_setting}')
        self.dimmer_step = 3
        #self.Parameters = Custom(polyglot, 'customparams')
        # subscribe to the events we want
        #polyglot.subscribe(polyglot.CUSTOMPARAMS, self.parameterHandler)
        #polyglot.subscribe(polyglot.POLL, self.poll)
        polyglot.subscribe(polyglot.START, self.start, self.address)
        polyglot.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.poly.subscribe(self.poly.CONFIGDONE, self.configDoneHandler)
               

        # start processing events and create add our controller node
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()
        self.node = self.poly.getNode(address)
        self.load_and_restore_retained_state()
        self.adr_list = []
        self.adr_list.append(address)
        self.node_ready = True




    def start(self):
        logging.info('start - udiYoDimmer')
        while not self.node_ready  or not self.configDone:
            time.sleep(0.5)
        #self.my_setDriver('ST', 0)
        self.my_setDriver('GV30', 0)
        # Create schedule node before device online check
        self.yoDimmer = YoLinkDim(self.yoAccess, self.devInfo, self.updateStatus)
        time.sleep(2)
        self.yoDimmer.initNode()
        time.sleep(1)

        tries = 1
        while not self.yoDimmer.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        time.sleep(2)
        if self.yoDimmer.check_system_online():
            self.clear_offline_notice()
            self.yoDimmer.get_attributes()
            if not self.apply_retained_state(reason='startup'):
                live_dim = self.yoDimmer.get_data('brightness')
                if live_dim is not None:
                    self.dim_setting['dim'] = live_dim
                    self.yoDimmer.setBrightness(self.dim_setting['dim'])
            self.dim_setting['previous'] = self.yoDimmer.brightness
            self.yoDimmer.delayTimerCallback(self.updateDelayCountdown, self.timer_update)
        else:
            logging.warning(f'Device {self.name} is offline at start')
            self._was_offline = True
            self.set_offline_notice()
            self.my_setDriver('GV30', 0)
            if not self.has_retained_driver('ST'):
                self.my_setDriver('ST', 0)
            self.my_setDriver('GV20', 2)
        self.refresh_retain_driver(force=True)
        time.sleep(1)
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
                        self.my_setDriver('GV1', timeRemaining[delayInfo]['on'])
                        if max_delay < timeRemaining[delayInfo]['on']:
                            max_delay = timeRemaining[delayInfo]['on']
                    if 'off' in timeRemaining[delayInfo]:
                        self.my_setDriver('GV2', timeRemaining[delayInfo]['off'])
                        if max_delay < timeRemaining[delayInfo]['off']:
                            max_delay = timeRemaining[delayInfo]['off']
        self.timer_expires = time.time()+max_delay
      

    def stop (self):
        logging.info('Stop udiyoDimmer')
        self.persist_state(force=True)
        #self.my_setDriver('ST', 0)
        self.my_setDriver('GV30', 0)
        dimmer = self._get_dimmer('stop')
        if dimmer is not None:
            dimmer.shut_down()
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

    def _restore_retained_attrs(self, state, params):
        if isinstance(params.get('on_delay'), int) and params['on_delay'] >= 0:
            self.onDelay = params['on_delay']
        if isinstance(params.get('off_delay'), int) and params['off_delay'] >= 0:
            self.offDelay = params['off_delay']
        if isinstance(params.get('led_status'), int) and params['led_status'] in (0, 1):
            self._led_state = params['led_status']
        if isinstance(params.get('dim_down'), (int, float)) and 0 <= params['dim_down'] <= 100:
            self.dim_setting['dim_down'] = int(round(params['dim_down']))
        if isinstance(params.get('dim_up'), (int, float)) and 0 <= params['dim_up'] <= 100:
            self.dim_setting['dim_up'] = int(round(params['dim_up']))
        if isinstance(params.get('dim'), (int, float)) and 0 <= params['dim'] <= 100:
            self.dim_setting['dim'] = int(round(params['dim']))
            self.dim_setting['previous'] = self.dim_setting['dim']
        if state.get('power') in ('on', 'off'):
            self._power_state = state['power']
            self.last_state = state['power']
        if isinstance(state.get('brightness'), (int, float)) and 0 <= state['brightness'] <= 100:
            self._brightness = int(round(state['brightness']))
            self.dim_setting['dim'] = self._brightness
            self.dim_setting['previous'] = self._brightness

    def _collect_retain_snapshot(self, power=None, brightness=None, on_delay=None, off_delay=None, dim_up=None, dim_down=None, led_status=None):
        raw_power = power if power is not None else getattr(self, '_power_state', None)
        if raw_power is None:
            raw_power = getattr(self, 'last_state', None)
        norm_power = self._normalize_binary_state(raw_power)
        b_val = brightness if isinstance(brightness, (int, float)) and 0 <= brightness <= 100 else getattr(self, '_brightness', None)
        on_d = on_delay if isinstance(on_delay, int) and on_delay >= 0 else getattr(self, 'onDelay', None)
        off_d = off_delay if isinstance(off_delay, int) and off_delay >= 0 else getattr(self, 'offDelay', None)
        dim_cfg = getattr(self, 'dim_setting', None) if isinstance(getattr(self, 'dim_setting', None), dict) else {}
        d_up = dim_up if isinstance(dim_up, (int, float)) and 0 <= dim_up <= 100 else dim_cfg.get('dim_up')
        d_down = dim_down if isinstance(dim_down, (int, float)) and 0 <= dim_down <= 100 else dim_cfg.get('dim_down')
        led_val = led_status if isinstance(led_status, int) and led_status in (0, 1) else getattr(self, '_led_state', None)

        state_payload = {}
        params_payload = {}
        extra_drivers = {}

        if norm_power in ('on', 'off'):
            state_payload['power'] = norm_power
            extra_drivers['GV0'] = {'value': 1 if norm_power == 'on' else 0, 'uom': 25}
        if isinstance(b_val, (int, float)):
            bi = max(0, min(100, int(round(b_val))))
            state_payload['brightness'] = bi
            extra_drivers['ST'] = {'value': bi, 'uom': 51}
            extra_drivers['GV3'] = {'value': bi, 'uom': 51}
        if isinstance(on_d, int) and on_d >= 0:
            params_payload['on_delay'] = on_d
            extra_drivers['GV1'] = {'value': on_d * 60, 'uom': 57}
        if isinstance(off_d, int) and off_d >= 0:
            params_payload['off_delay'] = off_d
            extra_drivers['GV2'] = {'value': off_d * 60, 'uom': 57}
        if isinstance(d_down, (int, float)):
            ddi = max(0, min(100, int(round(d_down))))
            params_payload['dim_down'] = ddi
            extra_drivers['GV4'] = {'value': ddi, 'uom': 51}
        if isinstance(d_up, (int, float)):
            dui = max(0, min(100, int(round(d_up))))
            params_payload['dim_up'] = dui
            extra_drivers['GV5'] = {'value': dui, 'uom': 51}
        if isinstance(led_val, int) and led_val in (0, 1):
            params_payload['led_status'] = led_val
            extra_drivers['GV9'] = {'value': led_val, 'uom': 25}
        return state_payload, params_payload, extra_drivers

    def _detect_power_blink(self, dimmer, mode, retained):
        if not isinstance(retained, dict):
            return False
        state = retained.get('state', {})
        params = retained.get('params', {})
        live_power = self._normalize_binary_state(dimmer.get_data('state'))
        live_b = dimmer.get_data('brightness')
        live_led = self._normalize_led_state(dimmer.get_data('status', 'led'))
        if mode in ('state', 'all'):
            tp = state.get('power')
            if tp in ('on', 'off') and live_power in ('on', 'off') and live_power != tp:
                return True
            tb = state.get('brightness')
            if isinstance(tb, (int, float)) and isinstance(live_b, (int, float)) and int(round(live_b)) != int(round(tb)):
                return True
        if mode in ('params', 'all'):
            tl = params.get('led_status')
            if isinstance(tl, int) and tl in (0, 1) and live_led in (0, 1) and live_led != tl:
                return True
        return False

    def _reconcile_retained_state(self, mode, state, params, reason):
        dimmer = self._get_dimmer('_reconcile_retained_state')
        if dimmer is None or not dimmer.check_system_online():
            return []
        reconciled = []
        if mode in ('params', 'all'):
            target_led = params.get('led_status')
            if isinstance(target_led, int) and target_led in (0, 1):
                live_led = self._normalize_led_state(dimmer.get_data('status', 'led'))
                if live_led != target_led:
                    dimmer.set_attributes({'led': {'status': 'on' if target_led == 1 else 'off'}})
                    reconciled.append(f'led={target_led}')
        if mode in ('state', 'all'):
            target_power = state.get('power')
            target_b = state.get('brightness')
            live_power = self._normalize_binary_state(dimmer.get_data('state'))
            live_b = dimmer.get_data('brightness')
            if target_power == 'off':
                if live_power != 'off':
                    dimmer.setState('OFF')
                    reconciled.append('power=off')
            elif target_power == 'on':
                if isinstance(target_b, (int, float)) and target_b > 0:
                    ti = max(1, min(100, int(round(target_b))))
                    if live_power != 'on' or (isinstance(live_b, (int, float)) and int(round(live_b)) != ti):
                        dimmer.setBrightness(ti)
                        reconciled.append(f'brightness={ti}')
                elif live_power != 'on':
                    dimmer.setState('ON')
                    reconciled.append('power=on')
            elif isinstance(target_b, (int, float)) and target_b >= 0:
                ti = max(0, min(100, int(round(target_b))))
                if isinstance(live_b, (int, float)) and int(round(live_b)) != ti:
                    dimmer.setBrightness(ti)
                    reconciled.append(f'brightness={ti}')
        return reconciled

    def _get_dimmer(self, caller):
        dimmer = getattr(self, 'yoDimmer', None)
        if dimmer is None:
            logging.warning('udiYoDimmer.%s called before device initialization', caller)
        return dimmer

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
        dimmer = self._get_dimmer('checkOnline')
        if dimmer is None:
            return
        dimmer.refreshDevice()
    
    
    def checkDataUpdate(self):
        # Guard: defer if initialization not complete
        if not self.node_ready or not self.configDone:
            return
        dimmer = self._get_dimmer('checkDataUpdate')
        if dimmer is None:
            return
        if dimmer.data_updated():
            self.updateData()



    def updateData(self):
        logging.info('udiYoDimmer -  updateData{}'.format(self.schedule_selected))
        dimmer = self._get_dimmer('updateData')
        if dimmer is None:
            return

        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            message_info = dimmer.get_message_type()
            message_type = message_info[0] if isinstance(message_info, (list, tuple)) and len(message_info) >= 1 else None
            message_action = message_info[1] if isinstance(message_info, (list, tuple)) and len(message_info) >= 2 else None
            self.my_setDriver('TIME', dimmer.getLastUpdateTime(), 151)
            self.refresh_retain_driver(force=False)
            state = dimmer.get_data('state')
            if message_type in ['setAttributes', 'setDeviceAttributes']:
                logging.debug('Attributes updated')
                dimmer.ramp_up_time = dimmer.get_data('on', 'gradient')
                dimmer.ramp_down_time = dimmer.get_data('off', 'gradient')
                dimmer.min_level = dimmer.get_data('calibration', 'deviceAttributes')
                dimmer.max_level = dimmer.get_data('calibrationHigh', 'deviceAttributes')

            #self.dim_setting['dim'] = self.yoDimmer.brightness
            live_dim = dimmer.get_data('brightness')
            if live_dim is not None:
                self.dim_setting['dim'] = live_dim
            if dimmer.check_system_online():
                skip_persist = self.handle_retained_recovery(
                    dimmer, message_type, message_action, check_blink=True
                )
                #self.my_setDriver('ST', 1)
                self.my_setDriver('GV30', 1)               
                if state in[ 'ON', 'open', 'on', 'OPEN']:
                    self.my_setDriver('GV0', 1)
                elif  state in ['OFF', 'closed', 'off', 'CLOSED']:
                    self.my_setDriver('GV0', 0)
                else:
                    self.my_setDriver('GV0', 99)
                self._report_binary_state_change(state)
                self.last_state = state
                norm_power = self._normalize_binary_state(state)
                if norm_power in ('on', 'off') and not skip_persist:
                    self._power_state = norm_power
                if self.dim_setting['previous'] is None:
                    self.dim_setting['previous'] = dimmer.brightness
                tmp = self.dim_setting['previous']
                logging.debug(f'dim {dimmer.brightness} {tmp}')
                if dimmer.brightness >= self.dim_setting['previous'] + self.dimmer_step:
                    #logging.debug('dim UP detected')
                    self.node.reportCmd('FDUP')
                    dim_change = abs(dimmer.brightness - self.dim_setting['previous'])
                    dim_time = dimmer.ramp_up_time*(dim_change/(dimmer.max_level-dimmer.min_level))
                    time.sleep(dim_time)
                    self.node.reportCmd('FDSTOP')
                if dimmer.brightness <= self.dim_setting['previous'] - self.dimmer_step:
                    #logging.debug('dim DOWN detected')
                    self.node.reportCmd('FDDOWN')
                    dim_change = abs(dimmer.brightness - self.dim_setting['previous'])
                    dim_time = dimmer.ramp_down_time*(dim_change/(dimmer.max_level-dimmer.min_level))
                    time.sleep(dim_time)
                    self.node.reportCmd('FDSTOP')
                if self.dim_setting['previous'] != self.dim_setting['dim']:
                    self.dim_setting['previous'] = self.dim_setting['dim']
                    self.save_cmd_struct(self.dim_setting)
                led_state = dimmer.get_data('status', 'led')
                led_val = self._normalize_led_state(led_state)
                if isinstance(led_state, str):
                    if led_state.lower() == 'on':
                        self.my_setDriver('GV9', 1)
                    else:
                        self.my_setDriver('GV9', 0)
                else:
                    self.my_setDriver('GV9', None)
                if led_val in (0, 1) and not skip_persist:
                    self._led_state = led_val
                if isinstance(self.dim_setting['dim'], (int, float)) and not skip_persist:
                    self._brightness = max(0, min(100, int(round(self.dim_setting['dim']))))
                self.my_setDriver('GV3', self.dim_setting['dim'], 51)
                self.my_setDriver('ST', self.dim_setting['dim'], 51)
                self.my_setDriver('GV4', self.dim_setting['dim_down'], 51)
                self.my_setDriver('GV5', self.dim_setting['dim_up'], 51)
                #logging.debug('Timer info : {} '. format(time.time() - self.timer_expires))
                if time.time() >= self.timer_expires - self.timer_update and self.timer_expires != 0:
                    self.my_setDriver('GV1', 0)
                    self.my_setDriver('GV2', 0) 
                if dimmer.suspended:
                    self.my_setDriver('GV20', 1)
                else:
                    self.my_setDriver('GV20', 0)
                if not skip_persist:
                    self.persist_state(power=norm_power, brightness=self._brightness, led_status=led_val)
            else:
                self._was_offline = True
                #self.my_setDriver('ST', 0)
                self.my_setDriver('GV30', 0)    
                self.my_setDriver('GV20', 2)

            sch_info = dimmer.getScheduleInfo(self.schedule_selected)
            self.update_schedule_data(sch_info, self.schedule_selected)

    def updateStatus(self, data):
        logging.info('updateStatus - Switch')
        if self.yoDimmer is not None:   
            with self._update_lock:
                self.yoDimmer.updateStatus(data)
            self.updateData()
 
    def set_switch_on(self, command = None):
        logging.info('udiyoDimmer set_switch_on')  
        dimmer = self._get_dimmer('set_switch_on')
        if dimmer is None:
            return
        dimmer.setState('ON')
        self._power_state = 'on'
        self.last_state = 'on'
        self.persist_state(power='on')

    def set_switch_off(self, command = None):
        logging.info('udiYoDimmer set_switch_off')  
        dimmer = self._get_dimmer('set_switch_off')
        if dimmer is None:
            return
        dimmer.setState('OFF')
        self._power_state = 'off'
        self.last_state = 'off'
        self.persist_state(power='off')

    def set_switch_fon(self, command = None):
        logging.info('udiyoDimmer set_switch_on')  
        dimmer = self._get_dimmer('set_switch_fon')
        if dimmer is None:
            return
        dimmer.setState('ON')
        self._power_state = 'on'
        self.last_state = 'on'
        self.persist_state(power='on')

    def set_switch_foff(self, command = None):
        logging.info('udiYoDimmer set_switch_off')  
        dimmer = self._get_dimmer('set_switch_foff')
        if dimmer is None:
            return
        dimmer.setState('OFF')
        self._power_state = 'off'
        self.last_state = 'off'
        self.persist_state(power='off')


    def increase_level(self, command = None):
        logging.info(f'udiYoDimmer increase_level - {command}') 
        dimmer = self._get_dimmer('increase_level')
        if dimmer is None:
            return
        dimmer.brightness += self.dimmer_step
        dimmer.setBrightness(dimmer.brightness)


    def decrease_level(self, command = None):
        logging.info(f'udiYoDimmer decrease_level - {command}')
        dimmer = self._get_dimmer('decrease_level')
        if dimmer is None:
            return
        dimmer.brightness -= self.dimmer_step
        dimmer.setBrightness(dimmer.brightness) 

    def scene_dim(self, command = None):
        logging.info(f'udiYoDimmer scene_dim - {command}')
        dimmer = self._get_dimmer('scene_dim')
        if dimmer is None or command is None:
            return
        ctrl = str(command.get('cmd')  )
        if ctrl == 'FDUP':
            logging.debug('FDUP detected')
            self.dim_setting['dim'] = self.dim_setting['dim_up']
            dimmer.setBrightness(self.dim_setting['dim'], True)
            

            
            self.save_cmd_struct(self.dim_setting)
        elif ctrl == 'FDDOWN':
            logging.debug('FDDOWN detected')
            self.dim_setting['dim'] = self.dim_setting['dim_down']
            dimmer.setBrightness(self.dim_setting['dim'], True)
        
            self.save_cmd_struct(self.dim_setting)
        elif ctrl == 'FDSTOP':
            logging.debug('FDSTOP detected')

    def set_dimmer_level(self, command = None):
        if command is None:
            return
        brightness = int(command.get('value'))
        #self.brightness = brightness
        logging.info('udiYoDimmer set_dimmer_level:{}'.format(brightness) )
        if 0 >= brightness :
            #self.yoDimmer.setState('OFF')
            brightness = 0            
        elif 100 <=  brightness:
            brightness = 100
        dimmer = self._get_dimmer('set_dimmer_level')
        if dimmer is None:
            return
        dimmer.setBrightness(brightness) #????
        self.dim_setting['dim'] = brightness
        self._brightness = brightness
        self.save_cmd_struct(self.dim_setting)
        self.persist_state(brightness=brightness, power='on' if brightness > 0 else 'off')

    def setDimUp(self, command = None):
        logging.debug(f'setDimUp {command}')
        if command is None:
            return
        dimlvl = int(command.get('value'))
        self.dim_setting['dim_up'] = dimlvl
        self.my_setDriver('GV5', self.dim_setting['dim_up'])
        self.save_cmd_struct(self.dim_setting)
        self.persist_state(dim_up=dimlvl)

    def setDimDown(self, command = None):
        logging.debug(f'setDimDown {command}')
        if command is None:
            return
        dimlvl = int(command.get('value'))
        self.dim_setting['dim_down'] = dimlvl
        self.my_setDriver('GV4', self.dim_setting['dim_down'])
        self.save_cmd_struct(self.dim_setting)
        self.persist_state(dim_down=dimlvl)

    def switchControl(self, command):
        logging.info('udiYoDimmer switchControl')
        dimmer = self._get_dimmer('switchControl')
        if dimmer is None:
            return
        raw = extract_command_param(command, ('SWCTRL',))
        if raw is None:
            logging.warning(f'udiYoDimmer switchControl missing value in command: {command}')
            return
        try:
            ctrl = int(raw)
        except (ValueError, TypeError):
            logging.warning(f'udiYoDimmer switchControl invalid value {raw!r} in command: {command}')
            return
        logging.debug('switchControl : {}'.format(ctrl))
        if ctrl == 1:
            dimmer.setState('ON')
            self._power_state = 'on'
            self.last_state = 'on'
            self.persist_state(power='on')
        elif ctrl == 0:
            dimmer.setState('OFF')
            self._power_state = 'off'
            self.last_state = 'off'
            self.persist_state(power='off')
        elif ctrl == 2: #toggle
            state = str(dimmer.get_data('State'))
            logging.debug('switchControl : {}, {}'.format(ctrl, state))
            if state == 'on' or state == 'open' or state == 'ON' or state == 'OPEN':
                dimmer.setState('OFF')
                self._power_state = 'off'
                self.last_state = 'off'
                self.persist_state(power='off')
            elif state == 'off' or state == 'closed' or state == 'OFF' or state == 'CLOSED' :
                dimmer.setState('ON')
                self._power_state = 'on'
                self.last_state = 'on'
                self.persist_state(power='on')
            #Unknown remains unknown
        elif ctrl == 5:
            logging.info('switchControl set Delays Executed: {} {}'.format(self.onDelay, self.offDelay))
            #self.yolink.setMultiOutDelay(self.port, self.onDelay, self.offDelay)
            dimmer.setDelayList([{'on':self.onDelay, 'off':self.offDelay}]) 
            self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)

    def setOnDelay(self, command ):
        logging.info('udiYoDimmer setOnDelay')
        self.onDelay =int(command.get('value'))
        dimmer = self._get_dimmer('setOnDelay')
        if dimmer is None:
            return
        dimmer.setOnDelay(self.onDelay )
        self.my_setDriver('GV1', self.onDelay *60)

    def setOffDelay(self, command):
        logging.info('udiYoDimmer setOffDelay')
        self.offDelay  =int(command.get('value'))
        dimmer = self._get_dimmer('setOffDelay')
        if dimmer is None:
            return
        dimmer.setOffDelay(self.offDelay)
        self.my_setDriver('GV2', self.offDelay*60)

    def program_delays(self, command):
        logging.info('udiYoDimmer program_delays {}'.format(command))
        query = command.get("query")
        self.onDelay = int(query.get("ondelay.uom44"))
        self.offDelay = int(query.get("offdelay.uom44"))
        self.my_setDriver('GV1', self.onDelay * 60)
        self.my_setDriver('GV2', self.offDelay * 60 )
        dimmer = self._get_dimmer('program_delays')
        if dimmer is None:
            return
        dimmer.setDelayList([{'on':self.onDelay, 'off':self.offDelay}]) 
        self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)

    def set_attributes(self, command):
        logging.debug(f'set_attributes {command}')
        if not isinstance(command, dict):
            return
        dimmer = self._get_dimmer('set_attributes')
        if dimmer is None:
            return
        raw_val = self.extract_command_value(command, 'LEDCTRL')
        try:
            led_state = int(raw_val)
        except (TypeError, ValueError):
            logging.error(f'udiYoDimmer set_attributes invalid LED value in command: {command}')
            return
        if isinstance(led_state, int) and led_state in [0, 1]:
            logging.info('Set LED attribute to {}'.format(led_state))
            params = {}
            params['led'] = {}
            if led_state == 1:
                params['led']['status'] = 'on'
            else:
                params['led']['status'] = 'off'
            dimmer.set_attributes(params)
            self._led_state = led_state
            self.my_setDriver('GV9', led_state)
            self.persist_state(led_status=led_state)


    def lookup_schedule(self, command):
        logging.info('udiYoDimmer lookup_schedule {}'.format(command))
        self.schedule_selected = int(command.get('value'))
        dimmer = self._get_dimmer('lookup_schedule')
        if dimmer is None:
            return
        dimmer.refreshSchedules()

    def define_schedule(self, command):
        logging.info('udiYoSwitch define_schedule {}'.format(command))
        query = command.get("query")
        self.schedule_selected, params = self.prep_schedule(query)
        dimmer = self._get_dimmer('define_schedule')
        if dimmer is None:
            return
        dimmer.setSchedule(self.schedule_selected, params)


    def control_schedule(self, command):
        logging.info('udiYoSwitch control_schedule {}'.format(command))       
        query = command.get("query")
        self.activated, self.schedule_selected = self.activate_schedule(query)
        dimmer = self._get_dimmer('control_schedule')
        if dimmer is None:
            return
        dimmer.activateSchedule(self.schedule_selected, self.activated)

    def update(self, command = None):
        logging.info('udiYoDimmer Update Status')
        self.refresh_retain_driver(force=True)
        dimmer = self._get_dimmer('update')
        if dimmer is None:
            return
        dimmer.refreshDevice()
        dimmer.get_attributes()
        #self.yoDimmer.refreshSchedules()     


    commands = {
                'UPDATE': update,
                'DON'   : set_switch_on,
                'DOF'   : set_switch_off,
                'DFON'   : set_switch_fon,
                'DFOF'   : set_switch_foff,                
                'SWCTRL': switchControl, 
                'DIMLVL' : set_dimmer_level,
                'DIMUP' : setDimUp,
                'DIMDOWN' : setDimDown,
                'DELAYCTRL'    : program_delays, 
                'SETATTRIB'    : set_attributes,
                'SETRETAIN'    : set_retain_mode,
                #'LOOKUPSCH'    : lookup_schedule,
                #'DEFINESCH'    : define_schedule,
                #'CTRLSCH'      : control_schedule,
                'FDUP'          : scene_dim,
                'FDDOWN'        : scene_dim,
                'FDSTOP'        : scene_dim
                }





