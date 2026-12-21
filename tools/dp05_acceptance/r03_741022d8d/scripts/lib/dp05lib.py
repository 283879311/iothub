import asyncio, hashlib, json, os, sys, time, random
from pathlib import Path
from bleak import BleakClient, BleakScanner
import serial

CMD_RX = "6e400004-b5a3-f393-e0a9-e50e24dcca9e"
CMD_TX = "6e400005-b5a3-f393-e0a9-e50e24dcca9e"
DATA_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
DATA_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

def mask(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            low = str(k).lower()
            if any(x in low for x in ('token','password','passwd','secret')) and isinstance(v, (str, int)) and not isinstance(v, bool) and v:
                out[k] = '<redacted>'
            elif k in ('address','sta_ip','bssid','client_id','mac','bt_device_name','sta_ssid','connected_ssid','mqtt_host'):
                if isinstance(v, str) and v:
                    out[k] = '<redacted>' if k in ('address','bssid','mac','client_id','bt_device_name','sta_ssid','connected_ssid') else '<redacted-host>'
                else:
                    out[k] = mask(v)
            else:
                out[k] = mask(v)
        return out
    if isinstance(o, list):
        return [mask(x) for x in o]
    return o

def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')

class BleClient:
    def __init__(self, cli, address):
        self.cli = cli
        self.address = address
        self.buf = bytearray()
        self.pending = {}
        self.seq = 0
        self.token = None
        self.data_buf = bytearray()
        self.data_notifications = []
        self.data_log = []
        self.subscription_generation = 1
        self.last_cmd_time = 0.0

    @classmethod
    async def connect(cls, timeout=10, address=None, name_prefix='IotHubBLE-', direct=True):
        last = None
        deadline = time.time() + timeout
        # Fast path: connect directly to known/stable address without a full scan.
        if address and direct:
            try:
                cli = BleakClient(address, timeout=max(3, min(8, timeout)))
                await cli.connect()
                c = cls(cli, address)
                await cli.start_notify(CMD_TX, c._on_cmd)
                await cli.start_notify(DATA_TX, c._on_data)
                await asyncio.sleep(0.15)
                return c
            except Exception as e:
                last = e
        while time.time() < deadline:
            try:
                devs = await BleakScanner.discover(timeout=min(3, max(1, deadline - time.time())), return_adv=False)
                if address:
                    target = next((d for d in devs if d.address.upper() == address.upper()), None)
                    if target is None:
                        target = type('D', (), {'name': 'by-address', 'address': address})()
                else:
                    hits = [d for d in devs if (d.name or '').startswith(name_prefix)]
                    if len(hits) > 1:
                        raise RuntimeError(f'multiple BLE targets: {[(d.name,d.address) for d in hits]}')
                    target = hits[0] if hits else None
                if target is None:
                    await asyncio.sleep(0.5)
                    continue
                cli = BleakClient(target, timeout=20)
                await cli.connect()
                c = cls(cli, target.address)
                await cli.start_notify(CMD_TX, c._on_cmd)
                await cli.start_notify(DATA_TX, c._on_data)
                await asyncio.sleep(0.2)
                return c
            except Exception as e:
                last = e
                await asyncio.sleep(0.5)
        raise RuntimeError(f'BLE connect failed: {last}')

    def _on_cmd(self, _c, data):
        self.buf.extend(data)
        while True:
            try:
                txt = self.buf.decode('utf-8')
            except UnicodeDecodeError:
                return
            s = txt.lstrip('\n\r ')
            if not s:
                self.buf.clear(); return
            dec = json.JSONDecoder()
            try:
                obj, idx = dec.raw_decode(s)
            except Exception:
                return
            consumed = len(txt) - len(s) + idx
            while consumed < len(txt) and txt[consumed] in '\n\r':
                consumed += 1
            del self.buf[:consumed]
            if isinstance(obj, dict) and 'id' in obj:
                self.pending[obj['id']] = obj

    def _on_data(self, _c, data):
        b = bytes(data)
        self.data_notifications.append(b)
        self.data_log.append({'t': time.time(), 'len': len(b), 'data': b, 'sub_gen': self.subscription_generation})
        self.data_buf.extend(b)

    def clear_data(self):
        self.data_buf.clear()
        self.data_notifications.clear()

    def take_data(self):
        b = bytes(self.data_buf)
        self.data_buf.clear()
        self.data_notifications.clear()
        return b

    def data_log_mark(self):
        return len(self.data_log)

    def data_log_since(self, idx):
        return list(self.data_log[idx:])

    async def wait_data(self, n, timeout=3.0, settle=0.05):
        deadline = time.time() + timeout
        while time.time() < deadline and len(self.data_buf) < n:
            await asyncio.sleep(0.01)
        if len(self.data_buf) >= n:
            await asyncio.sleep(settle)
        return self.take_data()

    async def write_chunks(self, uuid, data, chunk=200, response=True, gap=0.0):
        for i in range(0, len(data), chunk):
            await self.cli.write_gatt_char(uuid, data[i:i+chunk], response=response)
            if gap:
                await asyncio.sleep(gap)

    async def raw_request(self, req, timeout=15, cmd_chunk=20):
        rid = req['id']
        payload = (json.dumps(req, separators=(',', ':')) + '\n').encode()
        wait = 0.25 - (time.time() - self.last_cmd_time)
        if wait > 0:
            await asyncio.sleep(wait)
        await self.write_chunks(CMD_RX, payload, chunk=cmd_chunk, response=True)
        self.last_cmd_time = time.time()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if rid in self.pending:
                return self.pending.pop(rid)
            if not self.cli.is_connected:
                raise ConnectionError('BLE disconnected')
            await asyncio.sleep(0.01)
        raise TimeoutError(f'no BLE response for {rid}')

    async def v1(self, cmd, args=None, timeout=15, token=True):
        self.seq += 1
        req = {"id": self.seq, "version": "1.0", "cmd": cmd, "args": args or {}}
        if token and self.token:
            req['token'] = self.token
        return await self.raw_request(req, timeout=timeout)

    async def login(self, username=None, password=None):
        if username is None:
            username = os.environ.get('IOTHUB_BLE_USER', 'admin')
        if password is None:
            password = os.environ.get('IOTHUB_BLE_PASSWORD')
        if not password:
            raise RuntimeError('IOTHUB_BLE_PASSWORD environment variable is required')
        r = await self.raw_request({"id": "login", "version": "1.0", "cmd": "auth.login", "args": {"username": username, "password": password}}, timeout=10)
        if r.get('ok'):
            self.token = (r.get('data') or {}).get('token')
            return r
        raise RuntimeError(f'login failed: {mask(r)}')

    async def data_write(self, data, chunk=240, response=True, gap=0.0):
        await self.write_chunks(DATA_RX, data, chunk=chunk, response=response, gap=gap)

    async def close(self):
        try:
            await self.cli.disconnect()
        except Exception:
            pass

class Uart:
    PARITY = {'none': serial.PARITY_NONE, 'even': serial.PARITY_EVEN, 'odd': serial.PARITY_ODD,
              'N': serial.PARITY_NONE, 'E': serial.PARITY_EVEN, 'O': serial.PARITY_ODD}
    def __init__(self, port='/dev/ttyUSB1'):
        self.port = port
        self.ser = None
    def configure(self, baud, data_bits=8, parity='none', stop_bits=1):
        if self.ser is not None:
            try: self.ser.close()
            except Exception: pass
        self.ser = serial.Serial(self.port, baudrate=baud, bytesize=data_bits,
                                 parity=self.PARITY[parity], stopbits=stop_bits,
                                 timeout=0, write_timeout=2)
        self.ser.reset_input_buffer()
    def close(self):
        if self.ser is not None:
            try: self.ser.close()
            except Exception: pass
            self.ser = None
    def flush_input(self):
        if self.ser is not None:
            self.ser.reset_input_buffer()
    def write(self, data):
        self.ser.write(data); self.ser.flush()
    def read_for(self, duration):
        end = time.time() + duration
        out = bytearray()
        while time.time() < end:
            n = self.ser.in_waiting
            if n:
                out.extend(self.ser.read(n))
            else:
                time.sleep(0.005)
        return bytes(out)
    def read_exact(self, n, timeout=3.0, settle=0.05):
        end = time.time() + timeout
        out = bytearray()
        while time.time() < end and len(out) < n:
            b = self.ser.read(min(4096, n - len(out)))
            if b:
                out.extend(b)
            else:
                time.sleep(0.005)
        if len(out) >= n:
            # drain extras briefly
            end2 = time.time() + settle
            while time.time() < end2:
                b = self.ser.read(4096)
                if b:
                    out.extend(b)
                    end2 = time.time() + settle
                else:
                    time.sleep(0.005)
        return bytes(out)

class Evidence:
    def __init__(self, path, reset=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.items = []
        if reset or not self.path.exists():
            self.path.write_text('')
    def add(self, **kw):
        kw.setdefault('ts', now_iso())
        self.items.append(kw)
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(kw, ensure_ascii=False) + '\n')
    def dump(self):
        return self.items

def make_payload(size, tag, seed, seven_bit=False, include_specials=True):
    tag_b = tag.encode('ascii')
    buf = bytearray(tag_b[:max(0, min(len(tag_b), size))])
    if include_specials and len(buf) + 4 <= size:
        buf.extend(b'\x00\xff\x0d\x0a')
    rng = random.Random(seed)
    while len(buf) < size:
        buf.append(rng.randrange(0, 128 if seven_bit else 256))
    if seven_bit:
        buf = bytearray(b & 0x7F for b in buf)
        # ensure 0x00, 0x7F, CR, LF present in first bytes
        if size >= 8:
            buf[0:4] = bytes([0x00, 0x7F, 0x0D, 0x0A])
        elif size >= 2:
            buf[0] = 0x00; buf[-1] = 0x7F
    else:
        # ensure 0x00,0xff,0x0d,0x0a present even with short payload
        if size >= 8:
            buf[0:4] = bytes([0x00, 0xFF, 0x0D, 0x0A])
        elif size >= 4:
            buf[0:4] = bytes([0x00, 0xFF, 0x0D, 0x0A])
    return bytes(buf[:size])

def sha256(b):
    return hashlib.sha256(b).hexdigest()

def brief(b, maxhex=80):
    h = b[:maxhex].hex()
    return h + ('...' if len(b) > maxhex else '')

async def get_datapipe(c):
    r = await c.v1('config.get', {'domains': ['datapipe']}, timeout=15)
    if not r.get('ok'):
        raise RuntimeError(f'config.get datapipe failed: {r}')
    return r['data']['datapipe']

async def set_routes(c, u, b, m, ev=None, label=''):
    r = await c.v1('config.set', {'patch': {'data_route_uart1': u, 'data_route_ble': b, 'data_route_mqtt': m}}, timeout=15)
    dp = await get_datapipe(c)
    saved = dp['saved']; eff = dp['effective']
    ok = (r.get('ok') and saved == {'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}
          and eff == saved and dp['loopback'] is False
          and dp['mqtt_exclusive'] == bool((m & 1) and not (b & 1)))
    rec = {'label': label, 'want': [u,b,m], 'set': mask(r), 'datapipe': dp, 'ok': bool(ok)}
    if ev is not None:
        ev.add(event='set_routes', **rec)
    if not ok:
        raise RuntimeError(f'set_routes mismatch: {rec}')
    return rec

async def get_uart_config(c):
    r = await c.v1('config.get', {'domains': ['uart']}, timeout=15)
    if not r.get('ok'):
        raise RuntimeError(f'config.get uart failed: {r}')
    return r['data']['uart']

async def get_uart_runtime(c):
    r = await c.v1('uart.runtime', {}, timeout=15)
    if not r.get('ok'):
        raise RuntimeError(f'uart.runtime failed: {r}')
    return r['data']

async def wait_reboot_and_reconnect(old_client, timeout=25.0):
    # wait for BLE link drop or timeout briefly
    t0 = time.time()
    while time.time() - t0 < 6.0 and old_client.cli.is_connected:
        await asyncio.sleep(0.1)
    try:
        await old_client.close()
    except Exception:
        pass
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            c = await BleClient.connect(timeout=min(5, max(1, deadline - time.time())), address=env_addr(),
                                        name_prefix=os.environ.get('IOTHUB_BLE_NAME_PREFIX', 'IotHubBLE-'))
            await c.login()
            return c
        except Exception as e:
            last = e
            await asyncio.sleep(0.5)
    raise RuntimeError(f'reconnect after reboot failed: {last}')

def uart_matches_saved_active(pub, act, baud, data_bits, parity, stop_bits, frame):
    parity_map = {'none':0, 'even':2, 'odd':3}
    if 'baudrate' in pub:
        sb, sdb, sstop, sp = pub.get('baudrate'), pub.get('data_bits'), pub.get('stop_bits'), pub.get('parity')
    else:
        sb, sdb, sstop, sp = pub.get('uart_baudrate'), pub.get('uart_data_bits'), pub.get('uart_stop_bits'), parity_map.get(pub.get('uart_parity_mode'), -1)
    if sb != baud or sdb != data_bits or sstop != stop_bits or sp != parity_map[parity]:
        return False, f'saved mismatch {sb},{sdb},{sstop},{sp}'
    if not act:
        return False, 'active null'
    if act.get('data_bits') != data_bits or act.get('stop_bits') != stop_bits or act.get('parity') != parity_map[parity] or act.get('frame') != frame:
        return False, f'active mismatch {act}'
    ab = act.get('baudrate', 0)
    if ab <= 0 or abs(ab - baud) > max(1, baud * 0.02):
        return False, f'active baudrate {ab} vs {baud}'
    return True, 'ok'


def env_addr():
    return os.environ.get('IOTHUB_BLE_ADDR') or None

def env_uart_port():
    return os.environ.get('IOTHUB_UART_PORT', '/dev/ttyUSB1')

def evidence_path(filename):
    d = Path(os.environ.get('DP05_EVIDENCE_DIR', './dp05_evidence'))
    d.mkdir(parents=True, exist_ok=True)
    return str(d / filename)

async def open_session(timeout=8):
    c = await BleClient.connect(timeout=timeout, address=env_addr(),
                                name_prefix=os.environ.get('IOTHUB_BLE_NAME_PREFIX', 'IotHubBLE-'))
    await c.login()
    return c
