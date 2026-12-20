import asyncio, json, os, sys, time, threading, urllib.request, urllib.error, base64, hashlib, random, collections
from pathlib import Path
sys.path.insert(0, '/tmp/dp07a-r2-20261220/tools/dp05_acceptance')
from dp05lib import *
import paho.mqtt.client as paho

def env(name, default=None, required=False):
    v=os.environ.get(name, default)
    if required and not v: raise RuntimeError(f'{name} required')
    return v

MAC=(os.environ.get('IOTHUB_STA_MAC') or '').upper()
UP_TOPIC=f"iothub/{MAC}/data/up" if MAC else None
DOWN_TOPIC=f"iothub/{MAC}/data/down" if MAC else None
CUSTOM_RPC="iothub/rpc"; CUSTOM_RESP="iothub/rpc/resp"

class MqttPc:
    def __init__(self, host, port, client_id=None, username=None, password=None, tls=False, name='pc'):
        self.host=host; self.port=int(port)
        self.messages=[]; self.publish_acks=[]
        self.lock=threading.Lock()
        self.connected=threading.Event(); self.connect_rc=None; self.suback={}
        self.disconnect_events=[]
        cid=client_id or f"{name}-{int(time.time()*1000)}-{random.randint(1000,9999)}"
        self.client=paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=cid, clean_session=True,
                                protocol=paho.MQTTv311, reconnect_on_failure=False)
        if username: self.client.username_pw_set(username, password)
        if tls: self.client.tls_set()
        self.client.on_connect=self._on_connect
        self.client.on_message=self._on_message
        self.client.on_subscribe=self._on_subscribe
        self.client.on_disconnect=self._on_disconnect
        self.client.on_publish=self._on_publish
    @staticmethod
    def _rc(rc): return int(getattr(rc,'value',rc))
    def _on_connect(self,client,userdata,flags,reason_code,properties):
        self.connect_rc=self._rc(reason_code)
        if self.connect_rc==0: self.connected.set()
    def _on_disconnect(self,client,userdata,flags,reason_code,properties):
        self.disconnect_events.append((time.time(),self._rc(reason_code)))
    def _on_message(self,client,userdata,msg):
        with self.lock:
            self.messages.append({'t':time.time(),'topic':msg.topic,'payload':bytes(msg.payload),
                                  'qos':msg.qos,'retain':bool(msg.retain),'mid':getattr(msg,'mid',None),
                                  'dup':bool(getattr(msg,'dup',False))})
    def _on_subscribe(self,client,userdata,mid,reason_code_list,properties):
        self.suback[mid]=[self._rc(x) for x in reason_code_list]
    def _on_publish(self,client,userdata,mid,reason_code,properties):
        with self.lock:
            self.publish_acks.append({'t':time.time(),'mid':mid,'rc':self._rc(reason_code)})
    def connect(self,timeout=10):
        rc=self.client.connect(self.host,self.port,keepalive=30)
        if rc!=0: raise RuntimeError(f'mqtt connect rc={rc}')
        self.client.loop_start()
        if not self.connected.wait(timeout): raise TimeoutError(f'mqtt connect timeout rc={self.connect_rc}')
        if self.connect_rc!=0: raise RuntimeError(f'mqtt refused rc={self.connect_rc}')
        return self.connect_rc
    def subscribe(self,topic,qos=1,timeout=5):
        info=self.client.subscribe(topic,qos=qos)
        if info[0]!=paho.MQTT_ERR_SUCCESS: raise RuntimeError(f'subscribe failed {info}')
        mid=info[1]; deadline=time.time()+timeout
        while time.time()<deadline:
            if mid in self.suback: return self.suback[mid]
            time.sleep(0.01)
        raise TimeoutError(f'subscribe ack timeout {topic}')
    def publish(self,topic,payload,qos=1,retain=False,timeout=5):
        if isinstance(payload,str): payload=payload.encode()
        info=self.client.publish(topic,payload,qos=qos,retain=retain)
        if info.rc!=paho.MQTT_ERR_SUCCESS: raise RuntimeError(f'publish failed rc={info.rc}')
        info.wait_for_publish(timeout=timeout)
        if not info.is_published(): raise TimeoutError(f'publish not acked topic={topic}')
        return info.mid
    def mark(self):
        with self.lock: return len(self.messages)
    def since(self,idx):
        with self.lock: return list(self.messages[idx:])
    def wait_for(self,pred,timeout=5,start=0,poll=0.01):
        dl=time.time()+timeout
        while time.time()<dl:
            with self.lock: msgs=list(self.messages[start:])
            for m in msgs:
                if pred(m): return m
            time.sleep(poll)
        return None
    def wait_bytes(self,topic,nbytes,timeout=5,start=0,settle=0.05):
        dl=time.time()+timeout
        while time.time()<dl:
            with self.lock: msgs=[m for m in self.messages[start:] if m['topic']==topic]
            total=sum(len(m['payload']) for m in msgs)
            if total>=nbytes:
                if settle:
                    t_end=time.time()+settle
                    while time.time()<t_end:
                        with self.lock: msgs2=[m for m in self.messages[start:] if m['topic']==topic]
                        if sum(len(m['payload']) for m in msgs2)>total:
                            msgs=msgs2; total=sum(len(m['payload']) for m in msgs); t_end=time.time()+settle
                        else: time.sleep(0.01)
                return b''.join(m['payload'] for m in msgs), msgs
            time.sleep(0.01)
        with self.lock: msgs=[m for m in self.messages[start:] if m['topic']==topic]
        return b''.join(m['payload'] for m in msgs), msgs
    def clear(self):
        with self.lock: self.messages.clear(); self.publish_acks.clear()
    def close(self):
        try: self.client.loop_stop()
        except Exception: pass
        try: self.client.disconnect()
        except Exception: pass

def parse_pipe_lines(text):
    """Parse device diag pipe snapshot lines: (dev_uptime_ms, port, rx, peak, overrun, tx, drop, busy_timeout)."""
    import re
    out=[]
    pat=re.compile(r'I \((\d+)\) diag: pipe\[(\d)\] rx=(\d+) peak=(\d+) overrun=(\d+) tx=(\d+) drop=(\d+) busy_timeout=(\d+)')
    for m in pat.finditer(text):
        out.append({'dev_ms':int(m.group(1)),'port':int(m.group(2)),'rx':int(m.group(3)),'peak':int(m.group(4)),
                    'overrun':int(m.group(5)),'tx':int(m.group(6)),'drop':int(m.group(7)),'busy_timeout':int(m.group(8))})
    return out

def parse_puback_lines(text):
    import re
    out=[]
    pat=re.compile(r'I \((\d+)\) mqtt: MQTT_EVENT_PUBLISHED: broker ACK msg_id=(\d+) total_published=(\d+) dp_enq_bytes=(\d+)')
    for m in pat.finditer(text):
        out.append({'dev_ms':int(m.group(1)),'msg_id':int(m.group(2)),'total_published':int(m.group(3)),'dp_enq_bytes':int(m.group(4))})
    return out

def latest_pipe_snapshots(text):
    """Return dict port -> latest snapshot."""
    d={}
    for s in parse_pipe_lines(text):
        d[s['port']]=s
    return d

async def read_serial_snapshot(serial_path, wait_new=True, timeout=35.0):
    """Wait for fresh pipe lines appended to serial capture, return latest dict."""
    # placeholder helper; scripts parse serial file after tests
    return None

def parse_bletx_lines(text):
    import re
    out=[]
    pat=re.compile(r'I \((\d+)\) diag: ble_tx blocks deferred=(\d+) partial=(\d+) resumed=(\d+)')
    for m in pat.finditer(text):
        out.append({'dev_ms':int(m.group(1)),'deferred':int(m.group(2)),'partial':int(m.group(3)),'resumed':int(m.group(4))})
    return out

def parse_boot_epochs(text):
    lines=text.replace('\r','').splitlines()
    idx=[i for i,l in enumerate(lines) if 'iothub: [boot-1] app_uart_init' in l]
    bounds=[0]+idx+[len(lines)]
    out=[]
    for i in range(len(bounds)-1):
        seg='\n'.join(lines[bounds[i]:bounds[i+1]])
        out.append({'epoch':i,'lines':(bounds[i],bounds[i+1]-1),'text':seg})
    return out
