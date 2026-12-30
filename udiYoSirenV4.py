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
from yolinkSirenV3 import YoLinkSiren
from udiYolinkLib import extract_command_param


class udiYoSiren(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, node_queue,
        wait_for_node_done, checkNameSync, apply_profile_driver_names,
        set_offline_notice, clear_offline_notice, wait_for_device_online,
        runCmd, init_retain_tracking, has_retained_driver,
        refresh_retain_driver, load_and_restore_retained_state, persist_state,
        set_retain_mode, apply_retained_state,
    )

    id = 'YOSIREN'

    drivers = [
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Siren State'},
            {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Siren State (Legacy)'},
            {'driver': 'GV1', 'value': 0, 'uom': 58, 'name': 'Siren Duration'}, # seconds
            {'driver': 'GV2', 'value': 99, 'uom': 25, 'name': 'Supply State'},
            {'driver': 'GV3', 'value': 99, 'uom': 25, 'name': 'Sound Level'},
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},

            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},

             {'driver': 'TIME', 'value' :0, 'uom': 151, 'name': 'Last device update'},
            ]



    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        logging.debug('udiYoSiren INIT- {}'.format(deviceInfo['name']))
        self.name = name
        self.n_queue = []
        self.yoAccess = yoAccess
        self.devInfo =  deviceInfo
        self.yoSiren = None
        self.node_ready = False
        self.configDone = False
        self.system_ready=False
        self._update_lock = threading.Lock()
        self.last_state = ''
        self.timer_cleared = True
        self.timer_update = 5
        self.timer_expires = 0
        self.sirenState = 99 # needed as class c device - keep value until online again 
        self.init_retain_tracking()
        model = str(deviceInfo['modelName'][:6])        
        self.soundLevelSupport = model in ['YS7103']      
        #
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
        logging.info('Start - udiYoSiren')
        while not self.node_ready  or not self.configDone:
            time.sleep(0.5)
        self.my_setDriver('GV30', 0, True, True)

        self.yoSiren = YoLinkSiren(self.yoAccess, self.devInfo, self.updateStatus)
        
        time.sleep(2)
        self.yoSiren.initNode()
        time.sleep(1)
        tries = 1
        while not self.yoSiren.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        time.sleep(2)
        if self.yoSiren.check_system_online():
            self.clear_offline_notice()
        else:
            logging.warning(f'Device {self.name} is offline at start')
            self._was_offline = True
            self.set_offline_notice()
            self.my_setDriver('GV30', 0)
            if not self.has_retained_driver('ST'):
                self.my_setDriver('ST', 0)
            self.my_setDriver('GV20', 2)
        self.refresh_retain_driver(force=True)
        self.start_done()

        
    def stop (self):
        logging.info('Stop udiYoSiren')
        self.persist_state(force=True)
        self.my_setDriver('GV30', 0, True, True)
        siren = self.yoSiren
        if siren is not None:
            siren.shut_down()
        #if self.node:
        #    self.poly.delNode(self.node.address)

    def _get_siren(self, caller):
        if self.yoSiren is None:
            logging.warning(f'udiYoSiren - {caller} skipped; siren not initialized yet')
            return None
        return self.yoSiren
            
    def checkOnline(self):
        #get get info even if battery operated 
        siren = self._get_siren('checkOnline')
        if siren is None:
            return
        siren.refreshDevice()    


 

    def checkDataUpdate(self):
        siren = self._get_siren('checkDataUpdate')
        if siren is None:
            return
        if siren.data_updated():
            self.updateData()
        #if time.time() >= self.timer_expires - self.timer_update:
        #    self.my_setDriver('GV1', 0, True, False)
        #    self.my_setDriver('GV2', 0, True, False)


    def updateData(self):
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            siren = self._get_siren('updateData')
            if siren is None:
                return
            message_info = siren.get_message_type()
            if not isinstance(message_info, tuple) or len(message_info) != 2:
                return
            message_type = message_info[0]
            message_action = message_info[1] # if event some data may not be updated 
            unix_time = siren.get_report_time('reportAt')
            self.my_setDriver('TIME', unix_time, 151)
            self.refresh_retain_driver(force=False)
            state_list = ['normal', 'alert', 'off']
            if siren.check_system_online():
                state =  siren.get_data('state')
                logging.debug('Siren state {}'.format(state))
                if state in state_list:
  
                    self.my_setDriver('GV0', state_list.index(state), type=message_type)
                    self.my_setDriver('ST', state_list.index(state), type=message_type)
                else:
                    self.my_setDriver('GV0', 99)
                    self.my_setDriver('ST', 99)
                supply = siren.get_data('powerSupply')
                if supply in ['battery']:
                    logging.debug(f'udiYoSiren - getBattery: {supply} ')    
                    self.node.my_setDriver('GV2', siren.get_data('battery'), type=message_type)
                elif supply in ['ext_supply', 'usb']:
                    logging.debug('udiYoSiren - external Supply')    
                    self.my_setDriver('GV2', 98, type=message_type)
                else:
                    self.my_setDriver('GV2', 99, type=message_type)
                duration = siren.get_data('alarmDuration')
                logging.debug('AlarmDuration : {}'.format(duration))
                self.my_setDriver('GV1', duration, type=message_type)
                if self.soundLevelSupport:
                    sound_level = siren.get_data('soundLevel')
                    if sound_level in [1,100]:
                        sound_level = 1
                    elif sound_level in [2,104]:
                        sound_level = 2
                    elif sound_level in [3,110]:
                        sound_level = 3
                    elif sound_level in [0]:
                        sound_level = 0
                    else:
                        sound_level = 99
                else:   
                    sound_level = 98
                logging.debug('Sound Level : {}'.format(sound_level))                    
                self.my_setDriver('GV3', sound_level,  type=message_type)

                self.my_setDriver('GV30', 1)


                #logging.debug('Timer info : {} '. format(time.time() - self.timer_expires))
                if siren.suspended:
                    self.my_setDriver('GV20', 1, True, True)
                else:
                    self.my_setDriver('GV20', 0)
                self.persist_state()
            else:
                self._was_offline = True
                self.node.my_setDriver('GV30', 0)
                self.node.my_setDriver('GV20', 2)
                

    def updateStatus(self, data):
        logging.info('updateStatus - udiYoSiren')
        if self.yoSiren is not None:
            with self._update_lock:
                self.yoSiren.updateStatus(data)
            self.updateData()
    

    def sirenControl(self, command):
        logging.info('Siren Control')
        siren = self._get_siren('sirenControl')
        if siren is None:
            return
        raw = extract_command_param(command, ('SIRENCTRL',))
        if raw is None:
            logging.warning(f'Siren sirenControl missing value in command: {command}')
            return
        try:
            state = int(raw)
        except (ValueError, TypeError):
            logging.warning(f'Siren sirenControl invalid value {raw!r} in command: {command}')
            return
        if state == 1:
            siren.setState('on')
            self.sirenState = 1

        else:
            siren.setState('off')
            self.sirenState  = 0
        self.persist_state()




    def update(self, command = None):
        logging.info('Update Status Executed')
        self.refresh_retain_driver(force=True)
        siren = self._get_siren('update')
        if siren is None:
            return
        siren.refreshDevice()



    commands = {
                'UPDATE': update,
                'SIRENCTRL': sirenControl, 
                'SETRETAIN': set_retain_mode,
                }






