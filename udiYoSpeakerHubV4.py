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
import time
from yolinkSpeakerHubV3 import YoLinkSpeakerH

class udiYoSpeakerHub(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, bool2ISY, node_queue,
        wait_for_node_done, checkNameSync, apply_profile_driver_names,
        set_offline_notice, clear_offline_notice, wait_for_device_online,
        runCmd, init_retain_tracking, has_retained_driver,
        refresh_retain_driver, load_and_restore_retained_state, persist_state,
        set_retain_mode, apply_retained_state, handle_retained_recovery,
    )
    id = 'YOSPEAKERH'

    _RETAIN_DRIVER_MAP = {
        'GV0': {'section': 'params', 'key': 'volume', 'uom': 56, 'transform': lambda v: int(v)},
        'GV1': {'section': 'params', 'key': 'beep_enabled', 'uom': 25, 'transform': lambda v: int(v) == 1},
        'GV2': {'section': 'params', 'key': 'mute', 'uom': 25, 'transform': lambda v: int(v) == 1},
        'GV3': {'section': 'params', 'key': 'tone_idx', 'uom': 25, 'transform': lambda v: int(v)},
        'GV4': {'section': 'params', 'key': 'message_nbr', 'uom': 25, 'transform': lambda v: int(v)},
        'GV5': {'section': 'params', 'key': 'repeat', 'uom': 56, 'transform': lambda v: int(v)},
    }

    drivers = [
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Nodeserver Status'},
            {'driver': 'GV0', 'value': 7, 'uom': 56, 'name': 'Speaker volume'}, 
            {'driver': 'GV1', 'value': 0, 'uom': 25, 'name': 'Command Beep'}, 
            {'driver': 'GV2', 'value': 0, 'uom': 25, 'name': 'Mute'}, 
            {'driver': 'GV3', 'value': 0, 'uom': 25, 'name': 'Tone Type'}, 
            {'driver': 'GV4', 'value': 0, 'uom': 25, 'name': 'Message'}, 
            {'driver': 'GV5', 'value': 0, 'uom': 56, 'name': 'Repeat'},        
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'}, 
            {'driver': 'TIME', 'value' :0, 'uom': 151, 'name': 'Last device update'},
            ]
    '''
       drivers = [
            'GV0' = Volume
            'GV1' = BeepEnable
            'GV2' = Mute
            'GV3' = Tone
            'GV5' = Repeat

            'ST' = Online
            ]

    ''' 
   

    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        logging.debug('udiYoSpeakerHub INIT- {}'.format(deviceInfo['name']))
        self.name = name
        self.devInfo =  deviceInfo   
        self.yoAccess = yoAccess
        self.yoSpeakerHub = None
        self.node_ready = False
        self.configDone = False
        self.system_ready=False
        self._update_lock = threading.Lock()
        self.n_queue = []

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
        self.adr_list = []
        self.adr_list.append(address)
        self.volume = 8
        self.beepEnabled = False
        self.mute = False
        self.tone = 'none'
        self.repeat = 0
        self.messageNbr = 0
        self.tone_list = ['none', 'Emergency', 'Alert', 'Warn', 'Tip']
        self.init_retain_tracking()
        self.load_and_restore_retained_state()
        self.node_ready = True




    def start(self):
        logging.info('start - udiYoSpeakerHub')
        while not self.node_ready  or not self.configDone:
            time.sleep(0.5)
        self.my_setDriver('GV30', 0)
        self.my_setDriver('ST', 0)
        self.yoSpeakerHub  = YoLinkSpeakerH(self.yoAccess, self.devInfo, self.updateStatus)
        time.sleep(2)
        retained_params = self._retained_state.get('params', {}) if isinstance(getattr(self, '_retained_state', None), dict) else {}
        if 'volume' not in retained_params:
            self.volume = getattr(self.yoSpeakerHub, 'volume', 8)
        if 'beep_enabled' not in retained_params:
            self.beepEnabled = getattr(self.yoSpeakerHub, 'beepEnabled', False)
        if 'mute' not in retained_params:
            self.mute = getattr(self.yoSpeakerHub, 'mute', False)
        self.yoSpeakerHub.setMessageNbr(self.messageNbr)
        self.tone_list = ['none', 'Emergency', 'Alert', 'Warn', 'Tip']
        self.yoSpeakerHub.initNode()
        time.sleep(1)
        tries = 1
        while not self.yoSpeakerHub.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        if self.yoSpeakerHub.check_system_online():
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
        self.start_done()

    def bool2nbr (self, boolean):
        if boolean:
            return(1)
        else:
            return(0)
    '''
    def nbr2tone(self, tone):
        try:
            tones=['none','Emergency','Alert','Warn','Tip']  
            #for index in range(1,len(self.yoSpeakerHub.toneList)-1):
            #if tone == self.yoSpeakerHub.toneList[index]:
            return(self.tone_list.index(tone))
        except KeyError as e:
            logging.debug(f'Key error in tone2Nbr {e}')# if not found return None = 0
            return(0)
    '''


    def stop (self):
        logging.info('Stop udiYoSpeakerHub')
        self.persist_state(force=True)
        self.my_setDriver('GV30', 0)
        self.my_setDriver('ST', 0)
        speaker_hub = self.yoSpeakerHub
        if speaker_hub is not None:
            speaker_hub.shut_down()
        #if self.node:
        #    self.poly.delNode(self.node.address)

    def _restore_retained_attrs(self, state, params):
        if isinstance(params.get('volume'), (int, float)):
            self.volume = int(params['volume'])
        if isinstance(params.get('beep_enabled'), bool):
            self.beepEnabled = params['beep_enabled']
        if isinstance(params.get('mute'), bool):
            self.mute = params['mute']
        if isinstance(params.get('tone_idx'), int) and 0 <= params['tone_idx'] < len(self.tone_list):
            self.tone = self.tone_list[params['tone_idx']]
        if isinstance(params.get('message_nbr'), int):
            self.messageNbr = params['message_nbr']
        if isinstance(params.get('repeat'), int):
            self.repeat = params['repeat']

    def _collect_retain_snapshot(self):
        tone_idx = self.tone_list.index(self.tone) if self.tone in self.tone_list else 0
        params_payload = {
            'volume': int(self.volume) if isinstance(self.volume, (int, float)) else 8,
            'beep_enabled': bool(self.beepEnabled),
            'mute': bool(self.mute),
            'tone_idx': tone_idx,
            'message_nbr': int(self.messageNbr) if isinstance(self.messageNbr, int) else 0,
            'repeat': int(self.repeat) if isinstance(self.repeat, int) else 0,
        }
        return {}, params_payload, None

    def _reconcile_retained_state(self, mode, state, params, reason):
        if mode not in ('params', 'all'):
            return []
        speaker_hub = self._get_speaker_hub('_reconcile_retained_state')
        if speaker_hub is None or not speaker_hub.check_system_online():
            return []
        reconciled = []
        target_mute = params.get('mute')
        if isinstance(target_mute, bool):
            live_mute = getattr(speaker_hub, 'mute', None)
            if live_mute != target_mute:
                speaker_hub.setMute(target_mute)
                self.mute = target_mute
                reconciled.append(f'mute={target_mute}')
        target_beep = params.get('beep_enabled')
        if isinstance(target_beep, bool):
            live_beep = getattr(speaker_hub, 'beepEnabled', None)
            if live_beep != target_beep:
                speaker_hub.setBeepEnable(target_beep)
                self.beepEnabled = target_beep
                reconciled.append(f'beep={target_beep}')
        return reconciled

    def _get_speaker_hub(self, caller):
        if self.yoSpeakerHub is None:
            logging.warning(f'udiYoSpeakerHub - {caller} skipped; speaker hub not initialized yet')
            return None
        return self.yoSpeakerHub
            
    def checkOnline(self):
        speaker_hub = self._get_speaker_hub('checkOnline')
        if speaker_hub is None:
            return
        speaker_hub.refreshDevice() 
        
    def checkDataUpdate(self):
        speaker_hub = self._get_speaker_hub('checkDataUpdate')
        if speaker_hub is None:
            return
        if speaker_hub.data_updated():
            self.updateData()

    def updateLastTime(self):
        pass

    def updateData(self):
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            speaker_hub = self._get_speaker_hub('updateData')
            if speaker_hub is None:
                return
            message_info = speaker_hub.get_message_type()
            if not isinstance(message_info, tuple) or len(message_info) != 2:
                return
            message_type = message_info[0]
            message_action = message_info[1]
            self.my_setDriver('TIME', speaker_hub.getLastUpdateTime(), 151)
            self.refresh_retain_driver(force=False)
            logging.debug(f'TIME {speaker_hub.getLastUpdateTime()}')
            if speaker_hub.check_system_online():
                skip_persist = self.handle_retained_recovery(speaker_hub, message_type, message_action)
                self.volume = getattr(speaker_hub, 'volume', self.volume)
                self.beepEnabled = getattr(speaker_hub, 'beepEnabled', self.beepEnabled)
                self.mute = getattr(speaker_hub, 'mute', self.mute)
                self.my_setDriver('GV0', self.volume, type=message_type)
                self.my_setDriver('GV1', self.bool2ISY(self.beepEnabled), type=message_type)
                self.my_setDriver('GV2', self.bool2ISY(self.mute), type=message_type)
                tone_idx = self.tone_list.index(self.tone) if self.tone in self.tone_list else 0
                self.my_setDriver('GV3', tone_idx, type=message_type)
                self.my_setDriver('GV4', self.messageNbr, type=message_type)
                self.my_setDriver('GV5', self.repeat, type=message_type)
                self.my_setDriver('GV30', 1)
                self.my_setDriver('ST', 1, type=message_type)
                if speaker_hub.suspended:
                    self.my_setDriver('GV20', 1)
                else:
                     self.my_setDriver('GV20', 0)
                if not skip_persist:
                    self.persist_state()
            else:
                self._was_offline = True
                self.my_setDriver('GV30', 0)
                self.my_setDriver('ST', 0)
                self.my_setDriver('GV20', 2)
                #self.pollDelays()



    def updateStatus(self, data):
        logging.info('updateStatus - speakerHub')
        if self.yoSpeakerHub is not None:
            with self._update_lock:
                self.yoSpeakerHub.updateStatus(data)
            self.updateData()


    def setWiFi (self, command):
        logging.info('setWiFi')
        
    def setSSID (self, ssid):
        logging.info('setSSID')
        self.WiFiSSID = ssid

    def setPassword (self, password ):
        logging.info('setPassword')
        self.WiFipassword = password

    '''
    def setTone(self, command ):
        logging.info('udiYoSpeakerHub setTone')
        tone =int(command.get('value'))
        self.my_setDriver('GV3', tone )
        if tone == 0:
            self.yoSpeakerHub.setTone('none')
        elif tone == 1:
            self.yoSpeakerHub.setTone('Emergency')
        elif tone == 2:
            self.yoSpeakerHub.setTone('Alert')
        elif tone == 3:
            self.yoSpeakerHub.setTone('Warn')
        elif tone == 4:
            self.yoSpeakerHub.setTone('Tip')                        
  

    def setRepeat(self, command):
        logging.info('udiYoSpeakerHub setRepeat')
        self.repeat =int(command.get('value'))
        self.my_setDriver('GV5', self.repeat )
        self.yoSpeakerHub.setRepeat(self.repeat)
    '''
    def setMute(self, command):
        logging.info('udiYoSpeakerHub setMute')
        speaker_hub = self._get_speaker_hub('setMute')
        if speaker_hub is None:
            return
        val = (command or {}).get('value')
        if val is None and 'query' in (command or {}):
            val = (command or {}).get('query', {}).get('')
        try:
            mute_int = int(val)
        except (ValueError, TypeError):
            mute_int = 1 if not self.mute else 0
        self.mute = (mute_int == 1)
        self.my_setDriver('GV2', self.bool2ISY(self.mute))
        speaker_hub.setMute(self.mute)
        self.persist_state()

    def setBeepEnable(self, command):
        logging.info('udiYoSpeakerHub setBeepEnable')
        speaker_hub = self._get_speaker_hub('setBeepEnable')
        if speaker_hub is None:
            return
        val = (command or {}).get('value')
        if val is None and 'query' in (command or {}):
            val = (command or {}).get('query', {}).get('')
        try:
            beep_int = int(val)
        except (ValueError, TypeError):
            beep_int = 1 if not self.beepEnabled else 0
        self.beepEnabled = (beep_int == 1)
        self.my_setDriver('GV1', self.bool2ISY(self.beepEnabled))
        speaker_hub.setBeepEnable(self.beepEnabled)
        self.persist_state()
    '''
    def setVolume(self, command):
        logging.info('udiYoSpeakerHub setVolume')
        volume =int(command.get('value'))
        self.yoSpeakerHub.volume = volume
        self.my_setDriver('GV0',self.yoSpeakerHub.volume )
        self.yoSpeakerHub.setVolume(self.yoSpeakerHub.volume )

    def setMessage(self, command):
        logging.info('udiYoSpeakerHub setMessage')
        self.messageNbr =int(command.get('value'))
        self.my_setDriver('GV4',self.messageNbr )
        self.yoSpeakerHub.setMessageNbr(self.messageNbr )
        logging.info('udiYoSpeakerHub setMessage {} {}'.format(self.messageNbr, self.yoAccess.TtsMessages[self.messageNbr]))

    def playMessage(self, command = None ):
        logging.info('udiYoSpeakerHub playMessage')
        self.yoSpeakerHub.playAudio()
    '''
    def playMessageNew(self, command):
        try:
            logging.info(f'udiYoSpeakerHub playMessage {command}')
            speaker_hub = self._get_speaker_hub('playMessageNew')
            if speaker_hub is None:
                return
            query = (command or {}).get('query') or {}

            def _get_val(query_dict, key, uom, default):
                v = query_dict.get(f'{key}.uom{uom}')
                if v is None:
                    v = query_dict.get(key)
                if v is not None:
                    try:
                        return int(v)
                    except (ValueError, TypeError):
                        pass
                return default

            self.messageNbr = _get_val(query, 'message', 25, getattr(self, 'messageNbr', 0))
            tts_dict = getattr(self.yoAccess, 'TtsMessages', {}) or {}
            self.message = tts_dict.get(self.messageNbr)
            if self.message is None:
                self.message = tts_dict.get(str(self.messageNbr))
            if not self.message:
                logging.warning(f'udiYoSpeakerHub - Message index {self.messageNbr} not in TTS messages: {tts_dict}')
                self.message = f'Message {self.messageNbr}'

            self.volume = _get_val(query, 'volume', 56, getattr(self, 'volume', 8))
            self.tone_nbr = _get_val(query, 'tone', 25, 0)
            if 0 <= self.tone_nbr < len(self.tone_list):
                self.tone = self.tone_list[self.tone_nbr]
            else:
                self.tone = 'none'

            self.repeat = _get_val(query, 'repeat', 56, getattr(self, 'repeat', 0))
            speaker_hub.repeat = self.repeat

            self.my_setDriver('GV4', self.messageNbr)
            self.my_setDriver('GV0', self.volume)
            self.my_setDriver('GV3', self.tone_nbr)
            self.my_setDriver('GV5', self.repeat)

            logging.debug(f'play: {self.message} {self.tone} {self.volume} {self.repeat}')
            speaker_hub.playAudio(self.message, self.tone, self.volume, self.repeat)
            self.persist_state()

        except Exception as e:
            logging.error(f'Error playing message: {e}', exc_info=True)

    def update(self, command = None):
        logging.info('udiYoSpeakerHub Update Status')
        self.refresh_retain_driver(force=True)
        speaker_hub = self._get_speaker_hub('update')
        if speaker_hub is None:
            return
        speaker_hub.refreshDevice()
        #self.yoSpeakerHub.refreshSchedules()     


    commands = {
                'UPDATE'    : update,
                #'QUERY'     : update,
                #'VOLUME'    : setVolume,
                'BEEP'      : setBeepEnable,
                'MUTE'      : setMute,
                #'TONE'      : setTone,
                #'REPEAT'    : setRepeat,
                #'MESSAGE'   : setMessage,
                'PLAY'      : playMessageNew,
                'SETRETAIN' : set_retain_mode,
    }



