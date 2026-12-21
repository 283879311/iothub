import asyncio, base64, hashlib, json, os, random, re, sys, threading, time
from pathlib import Path

ROOT = Path(os.environ.get('R03_ROOT', '/tmp/dp-r03-device-20261221'))
sys.path.insert(0, str(ROOT / 'scripts/lib'))
from r2lib import *

SER = Path(os.environ.get('R03_SERIAL_LOG', str(ROOT / 'evidence/serial_console.log')))

def sha256b(b):
    return hashlib.sha256(b).hexdigest()

def mask_net(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            lk = str(k).lower()
            if lk in ('sta_ssid', 'sta_ip', 'sta_static_ip', 'sta_static_gateway',
                      'sta_static_netmask', 'sta_static_dns1', 'sta_static_dns2',
                      'mqtt_host', 'sta_password', 'bssid', 'connected_ssid', 'client_id',
                      'mac', 'password', 'token', 'mqtt_token', 'address', 'bt_device_name'):
                out[k] = '<redacted>' if isinstance(v, str) and v else v
            elif any(x in lk for x in ('token', 'password', 'passwd', 'secret')) and isinstance(v, (str, int)) and not isinstance(v, bool) and v:
                out[k] = '<redacted>'
            else:
                out[k] = mask_net(v)
        return out
    if isinstance(o, list):
        return [mask_net(x) for x in o]
    return o

def make_old_payload(scenario, rnd):
    tag = f'R03|S{scenario}|R{rnd}|OLD|'.encode('ascii')
    tail = f'|R03END|S{scenario}|R{rnd}|OLD'.encode('ascii')
    rng = random.Random(f'r03-s{scenario}-r{rnd}-old-v1')
    buf = bytearray(tag)
    buf.extend(b'\x00\xff\x0d\x0a')
    while len(buf) < 4096:
        buf.append(rng.randrange(256))
    buf[-len(tail):] = tail
    return bytes(buf[:4096])

def make_new_marker(scenario, rnd):
    tag = f'R03|S{scenario}|R{rnd}|NEW|'.encode('ascii')
    rng = random.Random(f'r03-s{scenario}-r{rnd}-new-v1')
    buf = bytearray(tag)
    while len(buf) < 128:
        buf.append(rng.randrange(33, 127))
    return bytes(buf[:128])

def analyze_pair(a, b):
    n = min(len(a), len(b))
    intervals = []
    st = None
    diff = 0
    for i in range(n):
        if a[i] != b[i]:
            diff += 1
            if st is None:
                st = i
        elif st is not None:
            intervals.append([st, i]); st = None
    if st is not None:
        intervals.append([st, n])
    first = intervals[0][0] if intervals else (None if len(a) == len(b) else n)
    last = None
    for i in range(n - 1, -1, -1):
        if a[i] != b[i]:
            last = i; break
    lcp = 0
    while lcp < n and a[lcp] == b[lcp]:
        lcp += 1
    lcs = 0
    while lcs < n and a[len(a) - 1 - lcs] == b[len(b) - 1 - lcs]:
        lcs += 1
    iv = [{'start': s, 'end': e, 'len': e - s, 'a_hex': a[s:e].hex(), 'b_hex': b[s:e].hex()} for s, e in intervals]
    return {'a_len': len(a), 'b_len': len(b), 'length_equal': len(a) == len(b),
            'a_sha256': sha256b(a), 'b_sha256': sha256b(b),
            'first_diff': first, 'last_diff': last, 'diff_byte_count': diff,
            'diff_intervals': iv, 'common_prefix_len': lcp, 'common_suffix_len': lcs}

def prefix_info(data, payload):
    return {'len': len(data), 'sha256': sha256b(data),
            'is_prefix': bool(len(data) <= len(payload) and payload.startswith(data)),
            'exact': bool(data == payload),
            'first_diff': next((i for i, (x, y) in enumerate(zip(data, payload)) if x != y),
                               (None if len(data) <= len(payload) else len(payload)))}

def serial_size():
    try:
        return SER.stat().st_size
    except FileNotFoundError:
        return 0

def serial_since(mark):
    try:
        with SER.open('rb') as f:
            f.seek(mark)
            return f.read().decode('utf-8', 'ignore').replace('\r', '')
    except Exception:
        return ''

def redact_line(s):
    s = re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])', '<mac>', s)
    s = re.sub(r'(?i)iothub-[0-9a-f]{12}', 'iothub-<mac>', s)
    s = re.sub(r'(?i)iothub/[0-9a-f]{12}/', 'iothub/<mac>/', s)
    s = re.sub(r"(?i)ssid='[^']*'", "ssid='<redacted>'", s)
    s = re.sub(r'(?i)connected with [^,\r\n]+', 'connected with <redacted>', s)
    s = re.sub(r'(?i)"(sta_ssid|connected_ssid|sta_ip|bssid|mac|address|password|token|mqtt_token|client_id|mqtt_host)"\s*:\s*"[^"]*"',
               lambda m: '"' + m.group(1) + '":"<redacted>"', s)
    s = re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', '<ip>', s)
    s = re.sub(r'(?i)(token|password|passwd|secret)=([^\s,;]+)', r'\1=<redacted>', s)
    return s

def parse_diag_cycles(text=None):
    if text is None:
        text = serial_since(0)
    cycles = []
    cur = None
    for idx, l in enumerate(text.splitlines()):
        m = re.match(r'^[IWE] \((\d+)\) diag: (.*)$', l)
        if not m:
            continue
        dev_ms = int(m.group(1)); body = m.group(2)
        if body.startswith('heap free='):
            if cur and len(cur['pipes']) == 3 and cur['ble_tx'] is not None:
                cycles.append(cur)
            cur = {'dev_ms': dev_ms, 'heap': body, 'ble_tx': None, 'pipes': {}, 'line_idx': idx}
        elif body.startswith('ble_tx blocks '):
            if cur is not None:
                mm = re.search(r'deferred=(\d+) partial=(\d+) resumed=(\d+)', body)
                if mm:
                    cur['ble_tx'] = {'deferred': int(mm.group(1)), 'partial': int(mm.group(2)), 'resumed': int(mm.group(3))}
        elif body.startswith('pipe['):
            if cur is not None:
                mm = re.match(r'pipe\[(\d)\] rx=(\d+) peak=(\d+) overrun=(\d+) tx=(\d+) drop=(\d+) busy_timeout=(\d+)', body)
                if mm:
                    cur['pipes'][int(mm.group(1))] = {
                        'rx': int(mm.group(2)), 'peak': int(mm.group(3)), 'overrun': int(mm.group(4)),
                        'tx': int(mm.group(5)), 'drop': int(mm.group(6)), 'busy_timeout': int(mm.group(7)),
                        'dev_ms': dev_ms,
                    }
    if cur and len(cur['pipes']) == 3 and cur['ble_tx'] is not None:
        cycles.append(cur)
    return cycles

def latest_complete_diag():
    cs = parse_diag_cycles()
    return cs[-1] if cs else None

async def wait_fresh_diag(after_dev_ms, timeout=40.0, extra_ms=80):
    deadline = time.monotonic() + timeout
    target = after_dev_ms + extra_ms
    while time.monotonic() < deadline:
        cs = [c for c in parse_diag_cycles()
              if c['dev_ms'] >= target and len(c['pipes']) == 3 and c['ble_tx'] is not None]
        if cs:
            return cs[-1]
        await asyncio.sleep(0.25)
    return None

async def wait_serial_event(mark, substr, timeout=4.0):
    t0 = time.monotonic_ns()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        txt = serial_since(mark)
        lines = txt.splitlines()
        hits = [(i, l) for i, l in enumerate(lines) if substr in l]
        if hits:
            i, l = hits[-1]
            m = re.match(r'^[IWE] \((\d+)\)', l)
            return {'found': True, 'substr': substr, 'line': redact_line(l),
                    'device_ms': int(m.group(1)) if m else None,
                    'line_index_in_excerpt': i, 'host_detect_ns': time.monotonic_ns(),
                    'host_detect_rel_ns': time.monotonic_ns() - t0}
        await asyncio.sleep(0.005)
    return {'found': False, 'substr': substr, 'host_detect_ns': time.monotonic_ns(),
            'host_detect_rel_ns': time.monotonic_ns() - t0}

class UartCapture:
    def __init__(self, uart):
        self.uart = uart
        self.lock = threading.Lock()
        self.segs = []
        self.out = bytearray()
        self.running = False
        self.thr = None
        self.errors = []

    def _run(self):
        while self.running:
            try:
                b = self.uart.ser.read(4096)
            except Exception as e:
                with self.lock:
                    self.errors.append(f'{type(e).__name__}: {e}')
                break
            if b:
                t = time.monotonic_ns(); b = bytes(b)
                with self.lock:
                    self.segs.append({'mono_ns': t, 'len': len(b), 'data': b, 'off': len(self.out)})
                    self.out.extend(b)
            else:
                time.sleep(0.001)

    def start(self):
        with self.lock:
            self.segs = []; self.out = bytearray(); self.errors = []
        self.running = True
        self.thr = threading.Thread(target=self._run, daemon=True)
        self.thr.start()

    def total_len(self):
        with self.lock:
            return len(self.out)

    def slice_from(self, start):
        with self.lock:
            return bytes(self.out[start:]), len(self.out)

    def slice_segs(self, start, end):
        with self.lock:
            out = []
            for s in self.segs:
                so = s['off']; eo = so + s['len']
                if eo <= start or so >= end:
                    continue
                a = max(start, so); z = min(end, eo)
                out.append({'mono_ns': s['mono_ns'], 'len': z - a, 'off': so,
                            'slice_off': a - so, 'data': s['data'][a - so:z - so]})
            return out

    def errors_copy(self):
        with self.lock:
            return list(self.errors)

    def stop(self):
        self.running = False
        if self.thr:
            self.thr.join(2.0)

class DiagBleClient(BleClient):
    def __init__(self, cli, address, conn_gen):
        super().__init__(cli, address)
        self.conn_gen = conn_gen
        self.raw_notifs = []
        self.armed = False
        self.arm_after_ns = 0
        self.arm_start_index = 0
        self.first_notify_seen = False
        self.first_notify = None
        self.first_notify_event = asyncio.Event()

    def _on_data(self, _c, data):
        t = time.monotonic_ns(); b = bytes(data)
        rec = {'seq': len(self.raw_notifs), 'mono_ns': t, 'len': len(b), 'data': b,
               'sub_gen': self.subscription_generation, 'conn_gen': self.conn_gen}
        self.raw_notifs.append(rec)
        if (self.armed and not self.first_notify_seen and
                rec['seq'] >= self.arm_start_index and t >= self.arm_after_ns):
            self.first_notify_seen = True
            self.first_notify = rec
            self.first_notify_event.set()
        super()._on_data(_c, data)

    def arm_old(self, after_ns, start_index):
        self.arm_after_ns = after_ns
        self.arm_start_index = start_index
        self.first_notify_seen = False
        self.first_notify = None
        self.first_notify_event = asyncio.Event()
        self.armed = True

    def disarm_old(self):
        self.armed = False

class DiagMqttPc(MqttPc):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.raw_msgs = []
        self.mq_lock = threading.Lock()

    def _on_message(self, client, userdata, msg):
        t = time.monotonic_ns(); b = bytes(msg.payload)
        with self.mq_lock:
            self.raw_msgs.append({'seq': len(self.raw_msgs), 'mono_ns': t, 'topic': msg.topic,
                                  'len': len(b), 'data': b, 'retain': bool(msg.retain)})
        super()._on_message(client, userdata, msg)

    def snapshot(self):
        with self.mq_lock:
            return list(self.raw_msgs)

async def wait_mqtt_state(c, backend, port, timeout=25):
    t0 = time.time(); last = None
    while time.time() - t0 < timeout:
        st = await c.v1('device.status', {}, timeout=10)
        cf = await c.v1('config.get', {'domains': ['mqtt']}, timeout=10)
        mq = (cf.get('data') or {}).get('mqtt') or {}
        md = (st.get('data') or {}).get('mqtt') or {}
        last = (mq, md, st)
        if mq.get('mqtt_backend') == backend and mq.get('mqtt_port') == port and md.get('connected') is True:
            return True, mq, md, st
        await asyncio.sleep(0.4)
    return False, (last[0] if last else None), (last[1] if last else None), (last[2] if last else None)

async def ensure_custom(c, label='custom'):
    cf = await c.v1('config.get', {'domains': ['mqtt']}, timeout=15)
    before = (cf.get('data') or {}).get('mqtt') or {}
    port = int(env('IOTHUB_CUSTOM_PORT', '1883'))
    if before.get('mqtt_backend') == 'custom' and before.get('mqtt_port') == port and (await c.v1('device.status', {}, timeout=10)).get('data', {}).get('mqtt', {}).get('connected') is True:
        return {'switched': False, 'before': mask_net(before), 'mqtt': mask_net(before), 'ok': True}
    patch = {'mqtt_backend': 'custom', 'mqtt_host': env('IOTHUB_CUSTOM_HOST', required=True),
             'mqtt_port': port, 'mqtt_use_tls': False, 'token_clear': True}
    r = await c.v1('config.set', {'patch': patch}, timeout=20)
    ok, mq1, md, st = await wait_mqtt_state(c, 'custom', port, timeout=25)
    rec = {'switched': True, 'before': mask_net(before), 'response': mask_net(r),
           'ok': bool(r.get('ok') and ok), 'mqtt': mask_net(mq1 or {}), 'status_mqtt': md}
    if not rec['ok']:
        raise RuntimeError(f'custom switch failed: {mask_net(r)}')
    return rec

async def restore_tb(c):
    patch = {'mqtt_backend': 'tb_selfhost', 'mqtt_host': env('IOTHUB_TB_HOST', required=True),
             'mqtt_port': int(env('IOTHUB_TB_PORT', '21883')), 'mqtt_use_tls': False,
             'mqtt_token': env('IOTHUB_TB_TOKEN', required=True)}
    r = await c.v1('config.set', {'patch': patch}, timeout=20)
    ok, mq1, md, st = await wait_mqtt_state(c, 'tb_selfhost', int(env('IOTHUB_TB_PORT', '21883')), timeout=30)
    rec = {'response': mask_net(r), 'ok': bool(r.get('ok') and ok),
           'mqtt': mask_net(mq1 or {}), 'status_mqtt': md}
    if not rec['ok']:
        raise RuntimeError(f'TB restore failed: {mask_net(r)}')
    return rec

async def get_datapipe(c):
    r = await c.v1('config.get', {'domains': ['datapipe']}, timeout=15)
    if not r.get('ok'):
        raise RuntimeError(f'config.get datapipe failed: {mask_net(r)}')
    return r['data']['datapipe']

async def set_routes_ble(c, u, b, m, label, ev=None):
    r = await c.v1('config.set', {'patch': {'data_route_uart1': u, 'data_route_ble': b, 'data_route_mqtt': m}}, timeout=20)
    dp = await get_datapipe(c)
    want = {'data_route_uart1': u, 'data_route_ble': b, 'data_route_mqtt': m}
    ok = bool(r.get('ok') and dp.get('saved') == want and dp.get('effective') == want and
              dp.get('loopback') is False and dp.get('mqtt_exclusive') == bool((m & 1) and not (b & 1)))
    rec = {'event': 'route_set', 'label': label, 'want': [u, b, m],
           'response': mask_net(r), 'datapipe': dp, 'ok': ok}
    if ev is not None:
        ev.add(**rec)
    if not ok:
        raise RuntimeError(f'route set {label} failed: {mask_net(r)} {dp}')
    await asyncio.sleep(0.2)
    return dp

async def check_identity(c, ev=None):
    info = await c.v1('device.info', {}, timeout=10)
    d = info.get('data') or {}
    ok = bool(info.get('ok') and d.get('device_id') == 'IotHub-C8E4' and
              d.get('build_sha') == '741022d8d' and d.get('firmware') == '1.3-24485527-dirty')
    if ev is not None:
        ev.add(event='identity', device_info=mask_net(info), ok=ok)
    if not ok:
        raise RuntimeError(f'identity mismatch: {mask_net(info)}')
    return info

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

class AdapterPower:
    def __init__(self):
        self.bus = None
        self.path = None

    async def open(self):
        self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        rep = await self.bus.call(Message(
            destination='org.bluez', path='/',
            interface='org.freedesktop.DBus.ObjectManager', member='GetManagedObjects'))
        objs = rep.body[0]
        self.path = next(p for p, v in objs.items() if 'org.bluez.Adapter1' in v)
        return self.path

    async def set_power(self, on):
        t0 = time.monotonic_ns()
        rep = await self.bus.call(Message(
            destination='org.bluez', path=self.path,
            interface='org.freedesktop.DBus.Properties', member='Set',
            signature='ssv', body=['org.bluez.Adapter1', 'Powered', Variant('b', bool(on))]))
        ok = bool(rep.message_type == MessageType.METHOD_RETURN)
        return {'rc': 0 if ok else 1, 't_call_ns': t0,
                't_return_ns': time.monotonic_ns(),
                'message_type': str(rep.message_type)}

    def close(self):
        if self.bus is not None:
            try: self.bus.disconnect()
            except Exception: pass
            self.bus = None
