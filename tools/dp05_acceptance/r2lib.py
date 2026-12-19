import asyncio, json, os, sys, time, threading, urllib.request, urllib.error, base64, hashlib, random, string
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dp05lib import *

import paho.mqtt.client as paho

def env(name, default=None, required=False):
    v = os.environ.get(name, default)
    if required and not v:
        raise RuntimeError(f'{name} required')
    return v

MAC = (os.environ.get('IOTHUB_STA_MAC') or '').upper()
UP_TOPIC = f"iothub/{MAC}/data/up" if MAC else None
DOWN_TOPIC = f"iothub/{MAC}/data/down" if MAC else None
CUSTOM_RPC = "iothub/rpc"
CUSTOM_RESP = "iothub/rpc/resp"

class MqttPc:
    def __init__(self, host, port, client_id=None, username=None, password=None, tls=False, name='pc'):
        self.host = host; self.port = int(port)
        self.messages = []
        self.lock = threading.Lock()
        self.connected = threading.Event()
        self.connect_rc = None
        self.suback = {}
        self.disconnect_events = []
        cid = client_id or f"{name}-{int(time.time()*1000)}-{random.randint(1000,9999)}"
        self.client = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=cid,
                                  clean_session=True, protocol=paho.MQTTv311,
                                  reconnect_on_failure=False)
        if username:
            self.client.username_pw_set(username, password)
        if tls:
            self.client.tls_set()
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.on_subscribe = self._on_subscribe
        self.client.on_disconnect = self._on_disconnect

    @staticmethod
    def _rc_value(rc):
        return int(getattr(rc, 'value', rc))

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        self.connect_rc = self._rc_value(reason_code)
        if self.connect_rc == 0:
            self.connected.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.disconnect_events.append((time.time(), self._rc_value(reason_code)))

    def _on_message(self, client, userdata, msg):
        with self.lock:
            self.messages.append({'t': time.time(), 'topic': msg.topic, 'payload': bytes(msg.payload),
                                  'qos': msg.qos, 'retain': bool(msg.retain)})

    def _on_subscribe(self, client, userdata, mid, reason_code_list, properties):
        self.suback[mid] = [self._rc_value(x) for x in reason_code_list]

    def connect(self, timeout=10):
        rc = self.client.connect(self.host, self.port, keepalive=30)
        if rc != 0:
            raise RuntimeError(f'mqtt connect rc={rc}')
        self.client.loop_start()
        if not self.connected.wait(timeout):
            raise TimeoutError(f'mqtt connect timeout rc={self.connect_rc}')
        if self.connect_rc != 0:
            raise RuntimeError(f'mqtt refused rc={self.connect_rc}')
        return self.connect_rc

    def subscribe(self, topic, qos=1, timeout=5):
        info = self.client.subscribe(topic, qos=qos)
        if info[0] != paho.MQTT_ERR_SUCCESS:
            raise RuntimeError(f'subscribe failed {info}')
        mid = info[1]
        deadline = time.time() + timeout
        while time.time() < deadline:
            if mid in self.suback:
                return self.suback[mid]
            time.sleep(0.01)
        raise TimeoutError(f'subscribe ack timeout {topic}')

    def publish(self, topic, payload, qos=1, retain=False, timeout=5):
        if isinstance(payload, str):
            payload = payload.encode()
        info = self.client.publish(topic, payload, qos=qos, retain=retain)
        if info.rc != paho.MQTT_ERR_SUCCESS:
            raise RuntimeError(f'publish failed rc={info.rc}')
        info.wait_for_publish(timeout=timeout)
        if not info.is_published():
            raise TimeoutError(f'publish not acked topic={topic}')
        return info.mid

    def mark(self):
        with self.lock:
            return len(self.messages)

    def since(self, idx):
        with self.lock:
            return list(self.messages[idx:])

    def wait_for(self, predicate, timeout=5, start=0, poll=0.01):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                msgs = list(self.messages[start:])
            for m in msgs:
                if predicate(m):
                    return m
            time.sleep(poll)
        return None

    def wait_bytes(self, topic, nbytes, timeout=5, start=0, settle=0.05):
        deadline = time.time() + timeout
        last_new = None
        while time.time() < deadline:
            with self.lock:
                msgs = [m for m in self.messages[start:] if m['topic'] == topic]
            total = sum(len(m['payload']) for m in msgs)
            if total >= nbytes:
                if settle:
                    await_time = time.time() + settle
                    while time.time() < await_time:
                        with self.lock:
                            msgs2 = [m for m in self.messages[start:] if m['topic'] == topic]
                        if sum(len(m['payload']) for m in msgs2) > total:
                            msgs = msgs2; total = sum(len(m['payload']) for m in msgs)
                            await_time = time.time() + settle
                        else:
                            time.sleep(0.01)
                return b''.join(m['payload'] for m in msgs), msgs
            time.sleep(0.01)
        with self.lock:
            msgs = [m for m in self.messages[start:] if m['topic'] == topic]
        return b''.join(m['payload'] for m in msgs), msgs

    def clear(self):
        with self.lock:
            self.messages.clear()

    def close(self):
        try:
            self.client.loop_stop()
        except Exception:
            pass
        try:
            self.client.disconnect()
        except Exception:
            pass

def http_json(method, url, body=None, headers=None, timeout=8, raw=False):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            hdrs.setdefault('Content-Type', 'application/json')
        elif isinstance(body, str):
            data = body.encode()
        else:
            data = body
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            return r.status, (b if raw else (json.loads(b.decode()) if b else None))
    except urllib.error.HTTPError as e:
        b = e.read()
        try:
            obj = json.loads(b.decode()) if b else None
        except Exception:
            obj = b.decode('utf-8','replace')
        return e.code, obj

def tb_base():
    return env('IOTHUB_TB_BASE', required=True)

def tb_api_key():
    return env('IOTHUB_TB_API_KEY', required=True)

def tb_headers(api_key=None):
    return {'X-Authorization': 'ApiKey ' + (api_key or tb_api_key()), 'Accept': 'application/json'}

def tb_request(method, path, body=None, timeout=8):
    return http_json(method, tb_base()+path, body=body, headers=tb_headers(), timeout=timeout)

async def ble_set_mqtt(c, patch, timeout=20):
    r = await c.v1('config.set', {'patch': patch}, timeout=timeout)
    return r

async def wait_mqtt_connected_ble(c, timeout=15, expect_connected=True):
    t0=time.time(); last=None
    while time.time()-t0 < timeout:
        r = await c.v1('device.status', {}, timeout=10)
        last = r
        m = (r.get('data') or {}).get('mqtt') or {}
        if bool(m.get('connected')) == expect_connected:
            return r
        await asyncio.sleep(0.5)
    raise TimeoutError(f'mqtt connected != {expect_connected}: {last}')
