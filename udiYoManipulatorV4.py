#!/usr/bin/env python3
"""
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
import time
from yolinkManipulatorV3 import YoLinkManipulator
from udiYoSchedule import udiYoSchedule
from udiYolinkLib import extract_command_param




class udiYoManipulator(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, prep_schedule,
        activate_schedule, update_schedule_data, node_queue,
        wait_for_node_done, checkNameSync, apply_profile_driver_names,
        set_offline_notice, clear_offline_notice, wait_for_device_online,
        runCmd, init_retain_tracking, has_retained_driver,
        refresh_retain_driver, load_and_restore_retained_state, persist_state,
        set_retain_mode, apply_retained_state, handle_retained_recovery,
    )
    id = 'YOMANIPU'

    _RETAIN_DRIVER_MAP = {
        'ST': {
            'section': 'state',
            'key': 'valve',
            'uom': 25,
            'transform': lambda v: 'open' if int(v) == 1 else ('closed' if int(v) == 0 else None),
        },
        'GV0': {
            'section': 'state',
            'key': 'valve',
            'uom': 25,
            'transform': lambda v: 'open' if int(v) == 1 else ('closed' if int(v) == 0 else None),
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
    }

    drivers = [
            {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Manipulator State (Legacy)'},
            {'driver': 'GV1', 'value': 0, 'uom': 57, 'name': 'On Delay Remaining'}, 
            {'driver': 'GV2', 'value': 0, 'uom': 57, 'name': 'Off Delay Remaining'}, 
            {'driver': 'BATLVL', 'value': 99, 'uom': 25, 'name': 'Battery Level'}, 
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            #{'driver': 'GV13', 'value': 0, 'uom': 25}, #Schedule index/no
            #{'driver': 'GV14', 'value': 99, 'uom': 25}, # Active
            #{'driver': 'GV15', 'value': 99, 'uom': 25}, #start Hour
            #{'driver': 'GV16', 'value': 99, 'uom': 25}, #start Min
            #{'driver': 'GV21', 'value': 99, 'uom': 25}, #start Min              
            #{'driver': 'GV17', 'value': 99, 'uom': 25}, #stop Hour                                              
            #{'driver': 'GV18', 'value': 99, 'uom': 25}, #stop Min
            #{'driver': 'GV22', 'value': 99, 'uom': 25}, #start Min              
            #{'driver': 'GV19', 'value': 0, 'uom': 25}, #days
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Manipulator State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},              
             {'driver': 'TIME', 'value' :0, 'uom': 151, 'name': 'Last device update'},            
            ]



    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        logging.debug('udiYoManipulator INIT- {}'.format(deviceInfo['name']))
        self.name = name
        self.n_queue = []
        self.yoAccess = yoAccess
        self.devInfo =  deviceInfo
        self.yoManipulator = None
        self.node_ready = False
        self.configDone = False
        self.system_ready=False
        self._update_lock = threading.Lock()
        self.last_state = ''
        self._last_reported_state = None
        self.timer_cleared = True
        self.timer_update = 5
        self.timer_expires = 0
        self.onDelay = 0
        self.offDelay = 0
        self.init_retain_tracking()
        self.scheduleSupport = True
        self.schedule_selected = 0
        self.valveState = 99 # needed as class c device - keep value until online again 
        #polyglot.subscribe(polyglot.POLL, self.poll)
        self.poly = polyglot
        self.poly.subscribe(polyglot.START, self.start, self.address)
        self.poly.subscribe(polyglot.STOP, self.stop)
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
        logging.info('Start - udiYoManipulator')
        while not self.node_ready or not self.configDone:
            time.sleep(0.5)
        self.my_setDriver('GV30', 0)
        # Create schedule node before device online check

        self.yoManipulator = YoLinkManipulator(self.yoAccess, self.devInfo, self.updateStatus)
        time.sleep(4)
        self.yoManipulator.initNode()
        time.sleep(1)
        tries = 1
        while not self.yoManipulator.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        if self.yoManipulator.check_system_online():
            self.clear_offline_notice()
            self.apply_retained_state(reason='startup')
        else:
            logging.warning(f'Device {self.name} is offline at start')
            self._was_offline = True
            self.set_offline_notice()
            self.my_setDriver('GV30', 0)
            if not self.has_retained_driver('ST'):
                self.my_setDriver('ST', 0)
            self.my_setDriver('GV20', 2)
        self.refresh_retain_driver(force=True)
        time.sleep(2)
        self.yoManipulator.delayTimerCallback(self.updateDelayCountdown, self.timer_update)
        self.start_done()

    def create_schedule_nodes(self):
        sch_address = self.address[4:14] + '_SCH'
        sch_address = self.poly.getValidAddress(sch_address)
        self.schedule = udiYoSchedule(self.poly, self.address, sch_address, 'Schedules', self.yoAccess, self.devInfo)
        self.adr_list.append(sch_address)
        return [sch_address]

    def stop (self):
        logging.info('Stop udiYoManipulator')
        self.persist_state(force=True)
        self.my_setDriver('GV30', 0)
        manipulator = self.yoManipulator
        if manipulator is not None:
            manipulator.shut_down()
        #if self.node:
        #    self.poly.delNode(self.node.address)

    def _normalize_valve_state(self, state):
        if not isinstance(state, str):
            return None
        s = state.strip().lower()
        if s in ('open', 'on'):
            return 'open'
        if s in ('closed', 'close', 'off'):
            return 'closed'
        return None

    def _restore_retained_attrs(self, state, params):
        if isinstance(params.get('on_delay'), int) and params['on_delay'] >= 0:
            self.onDelay = params['on_delay']
        if isinstance(params.get('off_delay'), int) and params['off_delay'] >= 0:
            self.offDelay = params['off_delay']
        valve = self._normalize_valve_state(state.get('valve'))
        if valve in ('open', 'closed'):
            self.last_state = valve
            self.valveState = 1 if valve == 'open' else 0

    def _collect_retain_snapshot(self, valve=None, on_delay=None, off_delay=None):
        norm_valve = self._normalize_valve_state(valve) if valve is not None else self._normalize_valve_state(self.last_state)
        on_d = on_delay if isinstance(on_delay, int) and on_delay >= 0 else self.onDelay
        off_d = off_delay if isinstance(off_delay, int) and off_delay >= 0 else self.offDelay
        state_payload = {}
        params_payload = {}
        extra_drivers = {}
        if norm_valve in ('open', 'closed'):
            state_payload['valve'] = norm_valve
            val = 1 if norm_valve == 'open' else 0
            extra_drivers['ST'] = {'value': val, 'uom': 25}
            extra_drivers['GV0'] = {'value': val, 'uom': 25}
        if isinstance(on_d, int) and on_d >= 0:
            params_payload['on_delay'] = on_d
            extra_drivers['GV1'] = {'value': on_d * 60, 'uom': 57}
        if isinstance(off_d, int) and off_d >= 0:
            params_payload['off_delay'] = off_d
            extra_drivers['GV2'] = {'value': off_d * 60, 'uom': 57}
        return state_payload, params_payload, extra_drivers

    def _reconcile_retained_state(self, mode, state, params, reason):
        if mode not in ('state', 'all'):
            return []
        manipulator = self._get_manipulator('_reconcile_retained_state')
        if manipulator is None or not manipulator.check_system_online():
            return []
        target_valve = self._normalize_valve_state(state.get('valve'))
        if target_valve in ('open', 'closed'):
            live_valve = self._normalize_valve_state(manipulator.get_data('state'))
            if live_valve != target_valve:
                manipulator.setState(target_valve)
                return [f'valve={target_valve}']
        return []

    def _get_manipulator(self, caller):
        if self.yoManipulator is None:
            logging.warning(f'udiYoManipulator - {caller} skipped; manipulator not initialized yet')
            return None
        return self.yoManipulator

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
        #get get info even if battery operated 
        manipulator = self._get_manipulator('checkOnline')
        if manipulator is None:
            return
        manipulator.refreshDevice()    

    def checkDataUpdate(self):
        manipulator = self._get_manipulator('checkDataUpdate')
        if manipulator is None:
            return
        if manipulator.data_updated():
            self.updateData()
        #if time.time() >= self.timer_expires - self.timer_update:
        #    self.my_setDriver('GV1', 0)
        #    self.my_setDriver('GV2', 0)


    def updateData(self):
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            manipulator = self._get_manipulator('updateData')
            if manipulator is None:
                return
            message_info = manipulator.get_message_type()
            if not isinstance(message_info, tuple) or len(message_info) != 2:
                return
            message_type = message_info[0]
            message_action = message_info[1]
            if message_action in ['getSchedules', 'setSchedules']:
                if self.schedule is not None:
                    self.schedule.update_schedule_data(source_device=manipulator)
            else:                

                unix_time = manipulator.get_report_time('reportAt')
                self.my_setDriver('TIME', unix_time, 151)
                self.refresh_retain_driver(force=False)
                if manipulator.check_system_online():
                    skip_persist = self.handle_retained_recovery(
                        manipulator, message_type, message_action
                    )
                    state =  manipulator.get_data('state')

                    if isinstance(state, str) and state.upper() == 'OPEN':
                        self.valveState = 1
                        self.my_setDriver('GV0', self.valveState, type = message_type )
                        self.my_setDriver('ST', self.valveState, type = message_type )
                    elif isinstance(state, str) and state.upper() == 'CLOSED':
                        self.valveState = 0
                        self.my_setDriver('GV0', self.valveState, type=message_type )
                        self.my_setDriver('ST', self.valveState, type=message_type )
                    else:
                        self.my_setDriver('GV0', 99)
                        self.my_setDriver('ST',99)
                    self._report_binary_state_change(state)
                    if not skip_persist:
                        self.last_state = state
                    self.my_setDriver('GV30', 1)
                    #logging.debug('Timer info : {} '. format(time.time() - self.timer_expires))
                    if time.time() >= self.timer_expires - self.timer_update and self.timer_expires != 0:
                        self.my_setDriver('GV1', 0)
                        self.my_setDriver('GV2', 0)  
                    #logging.debug('udiYoManipulator - getBattery: {}'.format(self.yoManipulator.getBattery()))    
                    self.my_setDriver('BATLVL', manipulator.get_data('battery'), type=message_type)      
                    if manipulator.suspended:
                        self.my_setDriver('GV20', 1)
                    else:
                        self.my_setDriver('GV20', 0)
                    if not skip_persist:
                        self.persist_state(valve=self._normalize_valve_state(state))

                else:
                    self._was_offline = True
                    self.my_setDriver('GV30', 0)
                    self.my_setDriver('GV20', 2)
                    #self.my_setDriver('GV13', self.schedule_selected)
                    #self.my_setDriver('GV14', 99)
                    #self.my_setDriver('GV15', 99, 25)
                    #self.my_setDriver('GV16', 99, 25)
                    #self.my_setDriver('GV17', 99, 25)
                    #self.my_setDriver('GV18', 99, 25)
                    #self.my_setDriver('GV19', 0)        


    def updateStatus(self, data):
        logging.info('updateStatus - udiYoManipulator')
        if self.yoManipulator is not None:
            with self._update_lock:
                self.yoManipulator.updateStatus(data)
            self.updateData()

      


    def updateDelayCountdown( self, timeRemaining):

        logging.debug('Manipulator updateDelayCountDown:  delays {}'.format(timeRemaining))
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
                    self.my_setDriver('GV0', self.valveState )
                    self.my_setDriver('ST', self.valveState )
        self.timer_expires = time.time()+max_delay
  
    def manipuControl(self, command):
        logging.info('Manipulator manipuControl')
        manipulator = self._get_manipulator('manipuControl')
        if manipulator is None:
            return
        raw = extract_command_param(command, ('MANCTRL',))
        if raw is None:
            logging.warning(f'Manipulator manipuControl missing value in command: {command}')
            return
        try:
            state = int(raw)
        except (ValueError, TypeError):
            logging.warning(f'Manipulator manipuControl invalid value {raw!r} in command: {command}')
            return
        if state == 1:
            manipulator.setState('open')
            self.last_state = 'open'
            self.valveState = 1
            self.persist_state(valve='open')
        elif state == 0:
            manipulator.setState('closed')
            self.last_state = 'closed'
            self.valveState = 0
            self.persist_state(valve='closed')
        elif state == 5:
            logging.info('manipuControl set Delays Executed: {} {}'.format(self.onDelay, self.offDelay))
            #self.yolink.setMultiOutDelay(self.port, self.onDelay, self.offDelay)
            manipulator.setDelayList([{'on':self.onDelay, 'off':self.offDelay}]) 
            self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)


    def set_open(self, command = None):
        logging.info('Manipulator - set_open')
        manipulator = self._get_manipulator('set_open')
        if manipulator is None:
            return
        manipulator.setState('open')
        self.last_state = 'open'
        self.valveState = 1
        self.persist_state(valve='open')

    def set_close(self, command = None):
        logging.info('Manipulator - set_close')
        manipulator = self._get_manipulator('set_close')
        if manipulator is None:
            return
        manipulator.setState('closed')
        self.last_state = 'closed'
        self.valveState = 0
        self.persist_state(valve='closed')


    def prepOnDelay(self, command ):

        self.onDelay =int(command.get('value'))
        logging.info('prepOnDelay {}'.format(self.onDelay))
        self.persist_state(on_delay=self.onDelay)
        #self.yoManipulator.setOnDelay(delay)
        #self.my_setDriver('GV1', delay*60)
        #self.my_setDriver('GV0',self.valveState  )
        #self.my_setDriver('ST',self.valveState  )

    def prepOffDelay(self, command):
        logging.info('setOnDelay Executed')
        self.offDelay =int(command.get('value'))
        logging.info('setOnDelay Executed {}'.format(self.offDelay))
        self.persist_state(off_delay=self.offDelay)

        #self.yoManipulator.setOffDelay(delay)
        #self.my_setDriver('GV2', delay*60)
        #self.my_setDriver('GV0',self.valveState  )
        #$self.my_setDriver('ST',self.valveState  )


    def update(self, command = None):
        logging.info('Update Status Executed')
        self.refresh_retain_driver(force=True)
        manipulator = self._get_manipulator('update')
        if manipulator is None:
            return
        manipulator.refreshDevice()

    def program_delays(self, command):
        logging.info('Manipulator program_delays {}'.format(command))
        manipulator = self._get_manipulator('program_delays')
        if manipulator is None:
            return
        on_raw = extract_command_param(command, ('ondelay',), allow_single_fallback=False)
        off_raw = extract_command_param(command, ('offdelay',), allow_single_fallback=False)
        if (on_raw is None or off_raw is None) and isinstance(command, dict):
            query = command.get("query")
            if isinstance(query, dict):
                if on_raw is None:
                    on_raw = query.get("ondelay.uom44")
                if off_raw is None:
                    off_raw = query.get("offdelay.uom44")
        if on_raw is None or off_raw is None:
            logging.warning(f'Manipulator program_delays missing delay parameters in command: {command}')
            return
        try:
            self.onDelay = int(on_raw)
            self.offDelay = int(off_raw)
        except (ValueError, TypeError):
            logging.warning(f'Manipulator program_delays invalid delay values ({on_raw!r}, {off_raw!r})')
            return
        self.my_setDriver('GV1', self.onDelay * 60)
        self.my_setDriver('GV2', self.offDelay * 60 )
        manipulator.setDelayList([{'on':self.onDelay, 'off':self.offDelay}]) 
        self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)

    commands = {
                'UPDATE': update,
                'MOPEN'   : set_open,
                'MCLOSE'   : set_close,
                'MANCTRL': manipuControl, 
                #'ONDELAY' : prepOnDelay,
                #'OFFDELAY' : prepOffDelay,
                'DELAYCTRL'    : program_delays, 
                'SETRETAIN'    : set_retain_mode,
                #'LOOKUPSCH'    : lookup_schedule,
                #'DEFINESCH'    : define_schedule,
                #'CTRLSCH'      : control_schedule,                
                }





