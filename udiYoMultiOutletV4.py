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

#import sys
import time
import threading
from yolinkMultiOutletV3 import YoLinkMultiOutlet
from udiYoSchedule import udiYoSchedule
import re

#assigned_addresses
class udiYoSubOutlet(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, prep_schedule, activate_schedule, update_schedule_data,
        node_queue, wait_for_node_done, mask2key, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, init_retain_tracking, has_retained_driver,
        refresh_retain_driver, load_and_restore_retained_state, persist_state,
        set_retain_mode, apply_retained_state,
    )
    id = 'YOSUBOUT'

    _RETAIN_DRIVER_MAP = {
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
    }

    drivers = [
            {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Outlet State (Legacy)'},
            {'driver': 'GV1', 'value': 0, 'uom': 57, 'name': 'On Delay Remaining'}, 
            {'driver': 'GV2', 'value': 0, 'uom': 57, 'name': 'Off Delay Remaining'}, 
            {'driver': 'GV4', 'value': 0, 'uom': 25, 'name': 'Outlet'},           
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Outlet State'},
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            ]

    
    def  __init__(self, polyglot, primary, address, name, port, yolink):
        super().__init__( polyglot, primary, address, name )
        self.yolink = yolink
        portStr = re.findall('[0-9]+', str(port))
        self.port  = int(portStr.pop())
        #self.port = int(port )
        self.last_state = 99
        self.timer_cleared = True
        self.timer_update = 5
        self.timer_expires = 0
        self.address = address
        self.name = name
        self.node = None
        self.portState = 0
        logging.debug('udiYoSubOutlet - init - port {}'.format(self.port))
        self.n_queue = [] 
        polyglot.subscribe(polyglot.START, self.start, self.address)
        polyglot.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.offDelay = 0
        self.onDelay = 0
        self.init_retain_tracking()


        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()
        self.node = polyglot.getNode(self.address)        
        self.load_and_restore_retained_state()
        time.sleep(1)

        


    def start (self):
        logging.debug('udiYoSubOutlet - start')
        #while 6 != len(self.drivers):
        #    logging.debug('Waiting for node {} to get created'.format(self.name))
        #time.sleep(1)
        while self.node == None:
            logging.debug('Waiting for node {} to get created'.format(self.name))
            time.sleep(1)

        self.my_setDriver('GV30', 1)
        self.my_setDriver('GV4', self.port)
        try:
            state = self.yolink.getMultiOutPortState(self.port)
            #self.my_setDriver('GV30', 1) 
            if state in ['ON','OPEN', 'on', 'open']:
                self.my_setDriver('GV0', 1) 
                self.my_setDriver('ST', 1) 
                self.portState = 1
            else:
                self.my_setDriver('GV0', 0) 
                self.my_setDriver('ST', 0) 
                self.portState = 0
        except Exception as e:
            logging.debug('Exception: {}'.format(e))
            self.my_setDriver('GV30', 0)
        self.refresh_retain_driver(force=True)
        self.system_ready=True

    def stop (self):
        logging.debug('udiYoSubOutlet - stop')
        self.persist_state(force=True)
        self.my_setDriver('GV30', 0)

    def _normalize_power_state(self, state):
        if isinstance(state, str):
            sl = state.strip().lower()
            if sl in ('on', 'open'):
                return 'on'
            if sl in ('off', 'closed', 'close'):
                return 'off'
        elif isinstance(state, int):
            if state == 1:
                return 'on'
            if state == 0:
                return 'off'
        return None

    def _restore_retained_attrs(self, state, params):
        if isinstance(params.get('on_delay'), int) and params['on_delay'] >= 0:
            self.onDelay = params['on_delay']
        if isinstance(params.get('off_delay'), int) and params['off_delay'] >= 0:
            self.offDelay = params['off_delay']
        p = self._normalize_power_state(state.get('power'))
        if p in ('on', 'off'):
            self.portState = 1 if p == 'on' else 0
            self.last_state = self.portState

    def _collect_retain_snapshot(self, power=None, on_delay=None, off_delay=None):
        norm_p = self._normalize_power_state(power) if power is not None else self._normalize_power_state(self.portState if self.last_state != 99 else None)
        on_d = on_delay if isinstance(on_delay, int) and on_delay >= 0 else self.onDelay
        off_d = off_delay if isinstance(off_delay, int) and off_delay >= 0 else self.offDelay
        state_payload = {}
        params_payload = {}
        extra_drivers = {}
        if norm_p in ('on', 'off'):
            state_payload['power'] = norm_p
            val = 1 if norm_p == 'on' else 0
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
        outlet = self._get_multi_outlet('_reconcile_retained_state')
        if outlet is None:
            return []
        target_p = self._normalize_power_state(state.get('power'))
        if target_p in ('on', 'off'):
            live_p = self._normalize_power_state(outlet.getMultiOutPortState(self.port))
            if live_p != target_p:
                outlet.setMultiOutState(self.port, 'ON' if target_p == 'on' else 'OFF')
                return [f'port{self.port}={target_p}']
        return []

    def _get_multi_outlet(self, caller):
        outlet = getattr(self, 'yolink', None)
        if outlet is None:
            logging.warning('udiYoSubOutlet.%s called before multi-outlet initialization', caller)
        return outlet
       
    def checkOnline(self):
        pass

    def checkDataUpdate(self):
        pass

    def updateOutNode(self, outletstate, onDelay, offDelay):
        logging.debug('udiYoSubOutlet - updateOutNode: state={} onD={} offD={}'.format(outletstate, onDelay, offDelay))
        if outletstate == 1:
            self.portState = 1
            self.my_setDriver('GV0', 1)
            self.my_setDriver('ST', 1) 
            #if self.last_state != outletstate:
            #    self.node.reportCmd('DON')
            self.my_setDriver('GV30', 1) 
        elif outletstate == 0:
            self.portState = 0
            self.my_setDriver('GV0', 0)
            self.my_setDriver('ST', 0) 
            #if self.last_state != outletstate:
            #    self.node.reportCmd('DOF')
            self.my_setDriver('GV30', 1)        
        else:
            self.portState = 99
            self.my_setDriver('GV0', 99)
            self.my_setDriver('ST', 99) 
            #self.my_setDriver('GV30', 0) 
        self.last_state = outletstate
        self.my_setDriver('GV1', onDelay)
        self.my_setDriver('GV2', offDelay)
        #logging.debug('Timer info : {} '. format(time.time() - self.timer_expires))
        if time.time() >= self.timer_expires - self.timer_update and self.timer_expires != 0:
            self.my_setDriver('GV1', 0)
            self.my_setDriver('GV2', 0)
        self.refresh_retain_driver(force=False)
        if not getattr(self, '_restoring_state', False) and outletstate in (0, 1):
            self.persist_state(power='on' if outletstate == 1 else 'off')

    def updateLastTime(self):
        pass
      
    def updateDelayCountdown(self, timeRemaining):
        logging.debug('udiYoSubOutlet updateDelayCountDown: port: {} delays: {}'.format(self.port, timeRemaining))
        max_delay = 0
        for delayInfo in range(0, len(timeRemaining)):

            if 'ch' in timeRemaining[delayInfo]:
                if timeRemaining[delayInfo]['ch'] == self.port:
                    if 'on' in timeRemaining[delayInfo]:
                        self.my_setDriver('GV1', timeRemaining[delayInfo]['on'])
                        if max_delay < timeRemaining[delayInfo]['on']:
                            max_delay = timeRemaining[delayInfo]['on']
                    if 'off' in timeRemaining[delayInfo]:
                        self.my_setDriver('GV2', timeRemaining[delayInfo]['off'])
                        if max_delay < timeRemaining[delayInfo]['off']:
                            max_delay = timeRemaining[delayInfo]['off']
        self.timer_expires = time.time()+max_delay
   
   
    def set_port_on(self, command = None):
        logging.info('udiYoSubOutlet set_port_on')
        outlet = self._get_multi_outlet('set_port_on')
        if outlet is None:
            return
        outlet.setMultiOutState(self.port, 'ON')
        self.portState = 1
        self.last_state = 1
        self.persist_state(power='on')

    def set_port_off(self, command = None):
        logging.info('udiYoSubOutlet set_port_off')
        outlet = self._get_multi_outlet('set_port_off')
        if outlet is None:
            return
        outlet.setMultiOutState(self.port, 'OFF')
        self.portState = 0
        self.last_state = 0
        self.persist_state(power='off')

    def switchControl(self, command):
        logging.info('udiYoSubOutlet switchControl')
        outlet = self._get_multi_outlet('switchControl')
        if outlet is None:
            return

        ctrl = int(command.get('value'))     
        if ctrl == 0:
            outlet.setMultiOutState(self.port, 'OFF')
            self.portState = 0
            self.last_state = 0
            self.persist_state(power='off')
        elif ctrl == 1:
            outlet.setMultiOutState(self.port, 'ON')
            self.portState = 1
            self.last_state = 1
            self.persist_state(power='on')

        elif ctrl == 2: #Toggle            
            if self.portState == 1 :
                outlet.setMultiOutState(self.port, 'OFF')
                self.portState = 0
                self.last_state = 0
                self.persist_state(power='off')
            elif self.portState == 0:
                outlet.setMultiOutState(self.port, 'ON')
                self.portState = 1
                self.last_state = 1
                self.persist_state(power='on')
        
        #elif ctrl == 3: #Fast OFF
        #    self.yolink.setMultiOutState(self.port, 'OFF')
        #    self.my_setDriver('GV0',0 )
        #    self.my_setDriver('ST', ) 
        #    self.node.reportCmd('DOF')
        #    self.portState = 0
        #                
        #elif ctrl == 4: # Fast ON
        #    self.yolink.setMultiOutState(self.port, 'ON')
        #    self.my_setDriver('ST',1 )
        #    self.node.reportCmd('DFON')
        #    self.portState = 1
        
        elif ctrl == 5: # Delay sets delays
            logging.info('udiYoSubOutlet set Delays Executed: {} {}'.format(self.onDelay, self.offDelay))
            #self.yolink.setMultiOutDelay(self.port, self.onDelay, self.offDelay)
            self.my_setDriver('GV1', self.onDelay * 60)
            self.my_setDriver('GV2', self.offDelay * 60 )
            outlet.setMultiOutDelayList([{'ch':self.port, 'on':self.onDelay, 'off':self.offDelay}]) 
            self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)

            #Unknown remains unknown

    def program_delays(self, command):
        logging.info('udiYoOutlet program_delays {}'.format(command))
        outlet = self._get_multi_outlet('program_delays')
        if outlet is None:
            return
        query = command.get("query")
        self.onDelay = int(query.get("ondelay.uom44"))
        self.offDelay = int(query.get("offdelay.uom44"))
        self.my_setDriver('GV1', self.onDelay * 60)
        self.my_setDriver('GV2', self.offDelay * 60 )
        outlet.setDelayList([{'on':self.onDelay, 'off':self.offDelay}]) 
        self.persist_state(on_delay=self.onDelay, off_delay=self.offDelay)
    
        
    def prepOnDelay(self, command ):
        logging.info('udiYoSubOutlet setOnDelay Executed')
        self.onDelay =int(command.get('value'))
        logging.info('udiYoSubOutlet prepOnDelay Executed {}'.format( self.onDelay ))



        

    def prepOffDelay(self, command):
        logging.info('udiYoSubOutlet setOffDelay Executed')
        self.offDelay =int(command.get('value'))
        logging.info('udiYoSubOutlet prepOffDelay Executed {}'.format( self.offDelay ))

  

    def update(self, command = None):
        logging.info('udiYoSubOutlet Update Executed')
        self.refresh_retain_driver(force=True)
        outlet = self._get_multi_outlet('update')
        if outlet is None:
            return
        outlet.refreshDevice()

    commands = {
                'SWCTRL'   : switchControl, 
                #'ONDELAY'  : prepOnDelay,
                #'OFFDELAY' : prepOffDelay,
                'DELAYCTRL'    : program_delays, 
                'UPDATE'   : update,
                'DON'      : set_port_on,
                'DOF'      : set_port_off,
                'SETRETAIN': set_retain_mode,
                }


class udiYoSubUSB(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, prep_schedule, activate_schedule, update_schedule_data,
        node_queue, wait_for_node_done, mask2key, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, init_retain_tracking, has_retained_driver,
        refresh_retain_driver, load_and_restore_retained_state, persist_state,
        set_retain_mode, apply_retained_state,
    )
    id = 'YOSUBUSB'

    _RETAIN_DRIVER_MAP = {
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
    }

    drivers = [
            {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'USB Power'},    
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'USB Power State'},
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            ]

    def  __init__(self, polyglot, primary, address, name, usbPort, yolink):
        super().__init__( polyglot, primary, address, name)   
        self.yolink = yolink
        
        portStr = re.findall('[0-9]+', str(usbPort))
        self.usbPort = int(portStr.pop())
        self.last_state = 99
        self.address = address
        self.portState = -1
        self.name = name
        self.node = None
        #self.port = port
        logging.debug('udiYoSubUSB - init - port {}'.format(self.usbPort))
        self.n_queue = []
        self.init_retain_tracking()
        polyglot.subscribe(polyglot.START, self.start, self.address)
        polyglot.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
       

        # start processing events and create add our controller node
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()
        self.node = polyglot.getNode(self.address)
        self.load_and_restore_retained_state()
        #time.sleep(1)
        




    def start (self):
        logging.debug('udiYoSubUSB {} - start'.format(self.name))
        #while 3 != len(self.drivers):
        #    logging.debug('Waiting for node {} to get created'.format(self.name))
        #    time.sleep(1)
        while self.node == None:
            logging.debug('Waiting for node {} to get created'.format(self.name))
            time.sleep(1)

        #self.my_setDriver('GV30', 1)
        try:
            state = self.yolink.getMultiOutUsbState(self.usbPort)
            if state.upper() == 'ON' or  state.upper() == 'OPEN':
                self.my_setDriver('GV0', 1) 
                self.my_setDriver('ST', 1) 
                self.portState = 1
            else:
                self.my_setDriver('GV0', 0) 
                self.my_setDriver('ST', 0) 
                self.portState = 0

    
        except Exception as e:
            logging.debug('Exception: {}'.format(e))
            #self.my_setDriver('GV30', 0)
        self.refresh_retain_driver(force=True)
        self.system_ready=True

    def stop (self):
        logging.info('udiYoSubUSB - stop')
        self.persist_state(force=True)
        self.my_setDriver('GV30', 0) 

    def _normalize_power_state(self, state):
        if isinstance(state, str):
            sl = state.strip().lower()
            if sl in ('on', 'open'):
                return 'on'
            if sl in ('off', 'closed', 'close'):
                return 'off'
        elif isinstance(state, int):
            if state == 1:
                return 'on'
            if state == 0:
                return 'off'
        return None

    def _restore_retained_attrs(self, state, params):
        p = self._normalize_power_state(state.get('power'))
        if p in ('on', 'off'):
            self.portState = 1 if p == 'on' else 0
            self.last_state = self.portState

    def _collect_retain_snapshot(self, power=None):
        norm_p = self._normalize_power_state(power) if power is not None else self._normalize_power_state(self.portState if self.portState in (0, 1) else None)
        state_payload = {}
        extra_drivers = {}
        if norm_p in ('on', 'off'):
            state_payload['power'] = norm_p
            val = 1 if norm_p == 'on' else 0
            extra_drivers['ST'] = {'value': val, 'uom': 25}
            extra_drivers['GV0'] = {'value': val, 'uom': 25}
        return state_payload, {}, extra_drivers

    def _reconcile_retained_state(self, mode, state, params, reason):
        if mode not in ('state', 'all'):
            return []
        outlet = self._get_multi_outlet('_reconcile_retained_state')
        if outlet is None:
            return []
        target_p = self._normalize_power_state(state.get('power'))
        if target_p in ('on', 'off'):
            live_p = self._normalize_power_state(outlet.getMultiOutUsbState(self.usbPort))
            if live_p != target_p:
                outlet.setUsbState(self.usbPort, 'ON' if target_p == 'on' else 'OFF')
                return [f'usb{self.usbPort}={target_p}']
        return []

    def _get_multi_outlet(self, caller):
        outlet = getattr(self, 'yolink', None)
        if outlet is None:
            logging.warning('udiYoSubUSB.%s called before multi-outlet initialization', caller)
        return outlet
    
    def checkOnline(self):
        pass

    def checkDataUpdate(self):
        pass

    def updateLastTime(self):
        pass

    def updateUsbNode(self, gv0):
        logging.info('udiYoSubUSB - updateUsbNode: {}'.format(gv0))
        self.my_setDriver('GV30', 1)
        self.my_setDriver('GV0', gv0)
        self.my_setDriver('ST', gv0)
        self.refresh_retain_driver(force=False)
        self.last_state = gv0
        self.portState = gv0
        if not getattr(self, '_restoring_state', False) and gv0 in (0, 1):
            self.persist_state(power='on' if gv0 == 1 else 'off')
        

    def usbControl(self, command):
        logging.info('udiYoSubUSB - usbControl')
        outlet = self._get_multi_outlet('usbControl')
        if outlet is None:
            return

        ctrl = int(command.get('value'))     
        if ctrl == 1:
            outlet.setUsbState(self.usbPort, 'ON')
            self.my_setDriver('GV0', 1)
            self.my_setDriver('ST', 1) 
            self.node.reportCmd('DON')
            self.portState = 1
            self.last_state = 1
            self.persist_state(power='on')
        elif ctrl == 0:
            outlet.setUsbState(self.usbPort, 'OFF')
            self.my_setDriver('GV0', 0)
            self.my_setDriver('ST', 0) 
            self.node.reportCmd('DOF')  
            self.portState = 0    
            self.last_state = 0
            self.persist_state(power='off')
        elif ctrl == 2:
            if self.portState == 1:
                outlet.setUsbState(self.usbPort, 'OFF')
                self.my_setDriver('GV0', 0)
                self.my_setDriver('ST', 0) 
                self.node.reportCmd('DOF')  
                self.portState = 0
                self.last_state = 0
                self.persist_state(power='off')
            elif self.portState == 0:
                outlet.setUsbState(self.usbPort, 'ON')
                self.my_setDriver('GV0', 1)
                self.my_setDriver('ST', 1)
                self.node.reportCmd('DON')
                self.portState = 1
                self.last_state = 1
                self.persist_state(power='on')

  
    def usb_on(self, command = None ):
        logging.info('udiYoSubUSB - usb_on')
        outlet = self._get_multi_outlet('usb_on')
        if outlet is None:
            return
        outlet.setUsbState(self.usbPort, 'ON')
        self.my_setDriver('GV0', 1) 
        self.my_setDriver('ST', 1)
        #self.node.reportCmd('DON')
        self.portState = 1
        self.last_state = 1
        self.persist_state(power='on')

    def usb_off(self, command = None):
        logging.info('udiYoSubUSB - usb_off')
        outlet = self._get_multi_outlet('usb_off')
        if outlet is None:
            return
        outlet.setUsbState(self.usbPort, 'OFF')
        self.my_setDriver('GV0', 0)
        self.my_setDriver('ST', 0)
        #self.node.reportCmd('DOF')  
        self.portState = 0    
        self.last_state = 0
        self.persist_state(power='off')

    def update(self, command = None):
        logging.info('Update Status Executed')
        self.refresh_retain_driver(force=True)
        outlet = self._get_multi_outlet('update')
        if outlet is None:
            return
        outlet.getMultiOutStates()

    commands = {
                 'USBCTRL': usbControl, 
                 'UPDATE' : update,
                 'DON'    : usb_on,
                 'DOF'    : usb_off,
                 'SETRETAIN': set_retain_mode,
                }

class udiYoMultiOutlet(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, prep_schedule,
        activate_schedule, update_schedule_data, node_queue,
        wait_for_node_done, mask2key, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, runCmd, init_retain_tracking,
        has_retained_driver, refresh_retain_driver,
        load_and_restore_retained_state, persist_state, set_retain_mode,
        apply_retained_state, handle_retained_recovery,
    )
    id = 'YOMULTIOUT'

    drivers = [

            {'driver': 'GV12', 'value': 99, 'uom': 25, 'name': 'Port'}, #Output
            {'driver': 'GV13', 'value': 0, 'uom': 25, 'name': 'Schedule Index'}, #Schedule index/no
            {'driver': 'GV14', 'value': 99, 'uom': 25, 'name': 'Activated'}, # Active
            {'driver': 'GV15', 'value': 0, 'uom': 19, 'name': 'On Hour'}, #start Hour
            {'driver': 'GV16', 'value': 0, 'uom': 44, 'name': 'On Minute'}, #start Min  
            {'driver': 'GV21', 'value': 0, 'uom': 57, 'name': 'On Sec'}, #start Sec              
            {'driver': 'GV17', 'value': 0, 'uom': 19, 'name': 'Off Hour'}, #stop Hour                                              
            {'driver': 'GV18', 'value': 0, 'uom': 44, 'name': 'Off Minute'}, #stop Min
            {'driver': 'GV22', 'value': 0, 'uom': 57, 'name': 'Off Sec'}, #stop Sec              
            {'driver': 'GV19', 'value': 0, 'uom': 25, 'name': 'Active Days'}, #days
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Node Server Status'},
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            {'driver': 'GV20', 'value': 0, 'uom': 25, 'name': 'Connection State'},
             {'driver': 'TIME', 'value' :0, 'uom': 151, 'name': 'Last device update'},            
            ]
    
    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        #super(YoLinkSW, self).__init__( csName, csid, csseckey, devInfo,  self.updateStatus, )
        
        logging.debug('MultiOutlet Node INIT')
 
        self.nodeName = address
        self.name = name
        self.yoAccess = yoAccess
        self.delaysActive = False
        self.nbrOutlets = 2
        self.nbrUsb = 0
 
        if deviceInfo['modelName'][:6] in ['YS6801']:
            self.nbrOutlets = 4
            self.nbrUsb = 1
        elif deviceInfo.get('type') not in ['MultiOutlet']:
            logging.error('Unsupported device : {}'.format(deviceInfo['modelName']))
            self.nbrUsb = 0
            self.nbrOutlets = 0
        self.ports =self.nbrOutlets + self.nbrUsb
        self.timer_update = 5
        self.devInfo =  deviceInfo
        self.yoMultiOutlet = None
        self.node_ready = False
        self.configDone = False
        self.system_ready=False
        self.main_node_ready = False
        self._update_lock = threading.Lock()
        self.subUsb = []
        self.subOutlet = []
        self.schedule_setected = 0
        self.scheduleSupport = True
        self.init_retain_tracking()
        self.n_queue = []
        
        #self.Parameters = Custom(polyglot, 'customparams')
        # subscribe to the events we want
        #polyglot.subscribe(polyglot.CUSTOMPARAMS, self.parameterHandler)
        #polyglot.subscribe(polyglot.POLL, self.poll)
        polyglot.subscribe(polyglot.START, self.start, self.address)
        polyglot.subscribe(polyglot.STOP, self.stop)
        polyglot.subscribe(polyglot.ADDNODEDONE, self.node_queue)
        polyglot.subscribe(polyglot.CONFIGDONE, self.configDoneHandler)

        # start processing events and create add our controller node
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()
        self.node = self.poly.getNode(address)
        self.load_and_restore_retained_state()
        self.adr_list = []
        self.adr_list.append(address)

        self.node_fully_config = False
        # Multi-outlet children are fixed at startup, so parent readiness waits for them.
        self.main_node_ready = True
        self.sub_nodes_ready = False
        while not self.sub_nodes_ready:
            time.sleep(0.5)
        self.node_ready = True
        self.schedule_selected = 0



    def start(self):
        #self.node_fully_config = False
        #self.usbExists = True
        logging.debug('start - udiYoMultiOutlet: {}'.format(self.devInfo['name']))
        while not self.main_node_ready or not self.configDone:
            time.sleep(0.5)
        self.my_setDriver('GV30', 0)
        self.yoMultiOutlet  = YoLinkMultiOutlet(self.yoAccess, self.devInfo, self.updateStatus)
        self.yoMultiOutlet.nbrOutlets = self.nbrOutlets
        self.yoMultiOutlet.nbrUsb = self.nbrUsb

        # Seed the MQTT request/retry path before entering the passive online wait.
        self.yoMultiOutlet.refreshDevice()

        tries = 1
        while not self.yoMultiOutlet.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        if self.yoMultiOutlet.check_system_online():
            self.clear_offline_notice()
        else:
            logging.warning(f'Device {self.name} is offline at start')
            self.set_offline_notice()
            self.my_setDriver('GV30', 0)
            self.my_setDriver('ST', 0)
            self.my_setDriver('GV20', 2)
 
        if self.yoMultiOutlet.nbrOutlets == 0:
            logging.debug(' No config yet {} {}'.format(self.yoMultiOutlet.nbrOutlets, self.yoMultiOutlet.check_system_online()))
            self.my_setDriver('GV20', 2)
            self.sub_nodes_ready = True
        else:
            self.yoMultiOutlet.delayTimerCallback (self.updateDelayCountdown, self.timer_update)
            time.sleep(2)
            logging.debug('multiOutlet past initNode')
            #self.ports = self.yoMultiOutlet.getMultiOutStates()
            #self.nbrOutlets = self.yoMultiOutlet.nbrOutlets
            #self.nbrUsb = self.yoMultiOutlet.nbrUsb
            #states = self.yoMultiOutlet.getMultiOutletstate()
            delays = self.yoMultiOutlet.refreshDelays()
            logging.debug('init data: outlets: {}, USB {}, delays{}'.format(self.nbrOutlets, self.nbrUsb, delays))
            self.subOutlet = {}
            self.subUsb = {}
            self.subOutletAdr ={}
            self.subUsbAdr = {}
            self.outletName = 'outlet'
            self.usbName = 'usb'
            #self.my_setDriver('GV30', 1)
            logging.debug('Checking/creating  Outlets  {}'.format(self.nbrOutlets))
            for port in range(0,self.nbrOutlets):
                try:
                    #logging.debug('Adding sub outlet : {}'.format(port))
                    self.subOutletAdr[port] =  self.address[3:14]+'_o' + str(port)
                    logging.debug('Adding Power outlet : {} {} {} {}'.format( self.address, self.subOutletAdr[port], 'Outlet-'+str(port+1), port))
                    self.subOutlet[port] = udiYoSubOutlet(self.poly, self.address, self.subOutletAdr[port], 'Outlet-'+str(port+1),port, self.yoMultiOutlet)
                    self.adr_list.append(self.subOutletAdr[port])
                    time.sleep(1) # ensure not too close calls for the different outlets
                                    
                except Exception as e:
                    logging.error('Failed to create {}: {}'.format(self.subOutletAdr[port], e))
            logging.debug('Checking/creating  USB  {}'.format(self.yoMultiOutlet.nbrUsb))
            for usb in range(0, self.nbrUsb): 
                try:
                    self.subUsbAdr[usb] = self.address[3:14]+'_u'+str(usb)
                    logging.debug('Adding USB outlet : {} {} {} {}'.format( self.address, self.subUsbAdr[usb] , 'USB-'+str(usb), usb))
                    self.subUsb[usb] = udiYoSubUSB(self.poly, self.address, self.subUsbAdr[usb] , 'USB-'+str(usb),usb, self.yoMultiOutlet)
                    self.adr_list.append(self.subUsbAdr[usb])  
                    time.sleep(1) # ensure not too close calls for the different usb ports (there is currently only 1)
                    self.usbExists = True

                except Exception as e:
                    logging.error('Failed to create {}: {}'.format(self.subUsbAdr[usb], e))
            
            self.node_fully_config = True
            logging.info('udiYoMultiOutlet - finished creating sub nodes - {} '.format(self.node_fully_config ))

            self.sub_nodes_ready = True

            #logging.debug(self.subnodeAdr)
            time.sleep(1)
            self.yoMultiOutlet.initNode()
            time.sleep(2)
            # deferred: refreshSchedules() will be invoked after startup to avoid API bursts
            tries = 1
            while not self.yoMultiOutlet.check_system_online() and tries <= 5:
                logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
                time.sleep(min(10, 2 * tries))
                tries += 1
            if self.yoMultiOutlet.check_system_online():
                self.clear_offline_notice()
                self.apply_retained_state(reason='startup')
            else:
                self._was_offline = True
                self.set_offline_notice()
                self.my_setDriver('GV30', 0)
                if not self.has_retained_driver('ST'):
                    self.my_setDriver('ST', 0)
                self.my_setDriver('GV20', 2)
            self.refresh_retain_driver(force=True)
            time.sleep(3)
            #self.yoMultiOutlet.refreshMultiOutlet()
            logging.debug('Finished  MultiOutlet start')
            self.start_done()

    def create_schedule_nodes(self):
        sch_address = self.address[4:14] + '_SCH'
        sch_address = self.poly.getValidAddress(sch_address)
        self.schedule = udiYoSchedule(self.poly, self.address, sch_address, 'Schedules', self.yoAccess, self.devInfo)
        self.adr_list.append(sch_address)
        return [sch_address]

    def updateDelayCountdown(self, timeRemaining):
        logging.debug('updateDelayCountdown - time: {}'.format(timeRemaining))
        for outlet in range(0,self.nbrOutlets):
            self.subOutlet[outlet].updateDelayCountdown(timeRemaining)


    def stop (self):
        logging.info('Stop udiYoMultiOutlet ')
        self.persist_state(force=True)
        for sub in (self.subOutlet.values() if isinstance(self.subOutlet, dict) else self.subOutlet):
            if hasattr(sub, 'persist_state'):
                sub.persist_state(force=True)
        for sub in (self.subUsb.values() if isinstance(self.subUsb, dict) else self.subUsb):
            if hasattr(sub, 'persist_state'):
                sub.persist_state(force=True)
        self.my_setDriver('GV30', 0)
        outlet = self._get_multi_outlet('stop')
        if outlet is not None:
            outlet.shut_down()

    def _reconcile_retained_state(self, mode, state, params, reason):
        reconciled = []
        sub_outlets = self.subOutlet.values() if isinstance(self.subOutlet, dict) else self.subOutlet
        for sub in sub_outlets:
            if hasattr(sub, 'apply_retained_state') and sub.apply_retained_state(reason=reason):
                reconciled.append(sub.address)
        sub_usbs = self.subUsb.values() if isinstance(self.subUsb, dict) else self.subUsb
        for sub in sub_usbs:
            if hasattr(sub, 'apply_retained_state') and sub.apply_retained_state(reason=reason):
                reconciled.append(sub.address)
        return reconciled

    def _get_multi_outlet(self, caller):
        outlet = getattr(self, 'yoMultiOutlet', None)
        if outlet is None:
            logging.warning('udiYoMultiOutlet.%s called before device initialization', caller)
        return outlet

    def checkOnline(self):
        # Guard: defer if initialization not complete
        if not self.node_ready or not self.configDone:
            return
        outlet = self._get_multi_outlet('checkOnline')
        if outlet is None:
            return
        outlet.refreshDevice() 



    def checkDataUpdate(self):
        # Guard: defer if initialization not complete
        if not self.node_ready or not self.configDone:
            return
        outlet = self._get_multi_outlet('checkDataUpdate')
        if outlet is None:
            return
        if outlet.data_updated():
            self.updateData()

    def updateData(self):
        outlet = self._get_multi_outlet('updateData')
        if outlet is None:
            return
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            message_info = outlet.get_message_type()
            message_action = message_info[1] if isinstance(message_info, (list, tuple)) and len(message_info) >= 2 else None
            if message_action in ['getSchedules', 'setSchedules']:
                if self.schedule is not None:
                    self.schedule.update_schedule_data(source_device=outlet)
                if outlet.check_system_online():
                    self.my_setDriver('GV30',1)
            else:
                outletStates =  outlet.getMultiOutStates()
                logging.debug('updateData - outlet states: {}'.format(outletStates))
                if self.node_fully_config:
                    self.refresh_retain_driver(force=False)
                    self.my_setDriver('GV30',1)
                    self.my_setDriver('ST',1)                    
                    self.my_setDriver('TIME', outlet.getLastUpdateTime(), 151)
                    if outlet.check_system_online():   
                        skip_persist = self.handle_retained_recovery(outlet, message_info[0] if isinstance(message_info, (list, tuple)) and len(message_info) >= 1 else None, message_action)
                        for port_index in range(0,self.nbrOutlets):
                            portName = 'port'+str(port_index)
                            state = 99
                            onDelay = 0
                            offDelay = 0
                            
                            if portName in outletStates:
                                if 'state' in outletStates[portName]:
                                    if outletStates[portName]['state'] == 'open':
                                        state = 1
                                    elif outletStates[portName]['state'] == 'closed':
                                        state = 0
                                else:
                                    logging.error(f'PortName {portName} not in outletState  {outletStates}')
                                if 'delays'in outletStates[portName] :
                                    if 'on' in outletStates[portName]['delays']:
                                        onDelay = outletStates[portName]['delays']['on']*60
                                    else:
                                        onDelay = 0
                                    if 'off' in outletStates[portName]['delays']:
                                        offDelay = outletStates[portName]['delays']['off']*60
                                    else:
                                        offDelay = 0
                                logging.debug('Updating subnode {}: {} {} {}'.format(port_index, state, onDelay, offDelay))
                                self.subOutlet[port_index].updateOutNode(state, onDelay, offDelay)
                            else:
                                logging.debug('Missing outlet state for %s on %s; leaving subnode in unknown state', portName, self.nodeName)
                                self.subOutlet[port_index].updateOutNode(state, onDelay, offDelay)

                        for usb in range(0,self.nbrUsb):   
                            state = 99    
                            usbName = 'usb'+str(usb)
                            usbState = outletStates.get(usbName, {}).get('state')
                            if usbState == 'open':
                                state = 1
                            elif usbState == 'closed':
                                state = 0
                            else:
                                logging.debug('Missing USB state for %s on %s; leaving subnode in unknown state', usbName, self.nodeName)
                            self.subUsb[usb].updateUsbNode(state)
                        if not skip_persist:
                            self.persist_state()
                else:

                    self._was_offline = True
                    self.my_setDriver('GV30',0)
                    self.my_setDriver('ST',0)
                    self.my_setDriver('GV20', 2)

                if not outlet.check_system_online():
                    logging.error( '{} - not on line'.format(self.nodeName))
                    self._was_offline = True
                    #self.my_setDriver('GV30', 0)
                    self.my_setDriver('GV20', 2)
                else:
                    self.my_setDriver('GV30', 1)
                    if outlet.suspended:
                        self.my_setDriver('GV20', 1)
                    else:
                        self.my_setDriver('GV20', 0)
                    
                sch_info = outlet.getScheduleInfo(self.schedule_selected)
                self.update_schedule_data(sch_info, self.schedule_selected)
 




    def updateStatus(self, data):
        
        logging.debug('updateStatus - udiYoMultiOutlet: {}'.format(self.devInfo['name']))
        outlet = self._get_multi_outlet('updateStatus')
        if outlet is not None:
            with self._update_lock:
                outlet.updateStatus(data)
            self.updateData()

        logging.debug( 'updateStatus data: {} {}'.format(self.node_fully_config, outlet.nbrOutlets if outlet is not None else 'NA' ))
        if not self.node_fully_config: # Device was never initialized
            logging.debug('Node server not fully configured yet')
            self.node_ready = True
            #self.yoMultiOutlet.refreshDevice()
            time.sleep(10.1)
            self.start()
            time.sleep(3)




    def lookup_schedule(self, command):
        logging.info('udiYoMultiOutlet lookup_schedule {}'.format(command))
        self.schedule_selected = int(command.get('value'))
        outlet = self._get_multi_outlet('lookup_schedule')
        if outlet is None:
            return
        outlet.refreshSchedules()

    def define_schedule(self, command):
        logging.info('udiYoSwitch define_schedule {}'.format(command))
        query = command.get("query")
        self.schedule_selected, params = self.prep_schedule(query)
        outlet = self._get_multi_outlet('define_schedule')
        if outlet is None:
            return
        outlet.setSchedule(self.schedule_selected, params)


    def control_schedule(self, command):
        logging.info('udiYoSwitch control_schedule {}'.format(command))       
        query = command.get("query")
        self.activated, self.schedule_selected = self.activate_schedule(query)
        outlet = self._get_multi_outlet('control_schedule')
        if outlet is None:
            return
        outlet.activateSchedule(self.schedule_selected, self.activated)
        

    def update(self, command = None):
        logging.info('udiYoMultiOutlet Update Executed')
        self.refresh_retain_driver(force=True)
        outlet = self._get_multi_outlet('update')
        if outlet is None:
            return
        outlet.refreshMultiOutlet()
        #self.yoMultiOutlet.refreshSchedules()     


    commands = {
                'UPDATE'        : update,
                'SETRETAIN'     : set_retain_mode,
                #'LOOKUPSCH'    : lookup_schedule,
                #'DEFINESCH'    : define_schedule,
                #'CTRLSCH'      : control_schedule,
                }




