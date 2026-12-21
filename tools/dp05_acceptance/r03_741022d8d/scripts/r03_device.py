import asyncio, base64, json, os, re, subprocess, sys, time, traceback
from pathlib import Path
from bleak import BleakClient

ROOT = Path(os.environ.get('R03_ROOT', '/tmp/dp-r03-device-20261221'))
sys.path.insert(0, str(ROOT / 'scripts'))
from r03lib import *

EV = Evidence(str(ROOT / 'evidence/r03_rounds.jsonl'), reset=True)
EVCTL = Evidence(str(ROOT / 'evidence/r03_control.jsonl'), reset=False)
RAW = ROOT / 'evidence/rounds'
RAW.mkdir(parents=True, exist_ok=True)
EXPECT_ROUTE_BASE = {'data_route_uart1': 2, 'data_route_ble': 5, 'data_route_mqtt': 2}

class RoundStop(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status
        self.reason = reason

def jwrite(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding='utf-8')

def save_ble_jsonl(path, notifs, t0):
    lines = []
    for i, x in enumerate(notifs):
        lines.append(json.dumps({
            'index': i, 'seq': x['seq'], 'mono_ns': x['mono_ns'], 'rel_ns': x['mono_ns'] - t0,
            'len': x['len'], 'sha256': sha256b(x['data']),
            'sub_gen': x['sub_gen'], 'conn_gen': x['conn_gen'],
            'data_b64': base64.b64encode(x['data']).decode('ascii'),
        }, ensure_ascii=False))
    Path(path).write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')

def save_uart_jsonl(path, segs, t0):
    lines = []
    for i, s in enumerate(segs):
        lines.append(json.dumps({
            'index': i, 'mono_ns': s['mono_ns'], 'rel_ns': s['mono_ns'] - t0,
            'len': s['len'], 'off': s['off'], 'slice_off': s['slice_off'],
            'sha256': sha256b(s['data']),
            'data_b64': base64.b64encode(s['data']).decode('ascii'),
        }, ensure_ascii=False))
    Path(path).write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')

def serial_event_order(lines):
    def idxs(sub):
        return [i for i, l in enumerate(lines) if sub in l]
    off = idxs('data TX subscribe off')
    disc = idxs('central disconnected')
    conn = idxs('central connected')
    on = idxs('data TX subscribe on')
    return {'sub_off_indices': off, 'disconnect_indices': disc,
            'connect_indices': conn, 'sub_on_indices': on,
            'sub_off_before_disconnect': bool(off and disc and off[0] < disc[0]),
            'disconnect_ms': disc, 'sub_off_ms': off}

def count_boot_markers(text):
    return len(re.findall(r'(?m)^rst:0x|App version:|boot: Loaded app from partition', text))

async def open_session(state, label, conn_gen):
    addr = env('IOTHUB_BLE_ADDR', required=True)
    cli = BleakClient(addr, timeout=15)
    await cli.connect()
    x = DiagBleClient(cli, addr, conn_gen)
    await cli.start_notify(CMD_TX, x._on_cmd)
    await cli.start_notify(DATA_TX, x._on_data)
    await asyncio.sleep(0.15)
    await x.login()
    EVCTL.add(event='ble_session_open', label=label, conn_gen=conn_gen,
              subscription_generation=x.subscription_generation)
    return x

async def disconnect_watcher(old_c, old_payload, t_pub_ns, power_ctl):
    rec = {'host_stop_notify_called_before_disconnect': False,
           'sub_gen_before': old_c.subscription_generation}
    try:
        await asyncio.wait_for(old_c.first_notify_event.wait(), timeout=6.0)
    except asyncio.TimeoutError:
        rec['error'] = 'first_notify_timeout'
        notifs = [x for x in old_c.raw_notifs if x['mono_ns'] >= t_pub_ns]
        b = b''.join(x['data'] for x in notifs)
        rec.update({'old_notify_count': len(notifs), 'old_final_rx_len': len(b),
                    'old_final_rx_sha256': sha256b(b), 'old_final_prefix': prefix_info(b, old_payload)})
        return rec
    first = old_c.first_notify
    pre = [x for x in old_c.raw_notifs if x['mono_ns'] >= t_pub_ns]
    pre_b = b''.join(x['data'] for x in pre)
    rec.update({
        't_first_notify_ns': first['mono_ns'], 'first_notify_len': first['len'],
        'first_notify_sha256': sha256b(first['data']),
        'pre_disc_notify_count': len(pre), 'pre_disc_bytes_len': len(pre_b),
        'pre_disc_bytes_sha256': sha256b(pre_b),
        'pre_disc_prefix': prefix_info(pre_b, old_payload),
    })
    rec['t_disconnect_req_ns'] = time.monotonic_ns()
    rec['disconnect_method'] = 'host_adapter_power_off_dbus'
    try:
        rec['power_off'] = await power_ctl.set_power(False)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and old_c.cli.is_connected:
            await asyncio.sleep(0.001)
        rec['host_is_connected_after_disconnect'] = bool(old_c.cli.is_connected)
        await asyncio.sleep(0.05)
        rec['disconnect_returned'] = bool(rec['power_off']['rc'] == 0 and not old_c.cli.is_connected)
    except Exception as e:
        rec['disconnect_returned'] = False
        rec['disconnect_error'] = f'{type(e).__name__}: {e}'
    rec['t_disconnect_return_ns'] = time.monotonic_ns()
    old_c.disarm_old()
    final = [x for x in old_c.raw_notifs if x['mono_ns'] >= t_pub_ns]
    fb = b''.join(x['data'] for x in final)
    # Close the old Bleak D-Bus client while already disconnected so BlueZ does not
    # retain duplicate StartNotify registrations for the next connection.
    try:
        await asyncio.wait_for(old_c.cli.disconnect(), timeout=3.0)
        rec['old_client_closed'] = True
    except Exception as e:
        rec['old_client_closed'] = False
        rec['old_client_close_error'] = f'{type(e).__name__}: {e}'
    # Restore host adapter power immediately after the physical link drop is confirmed.
    try:
        rec['power_on'] = await power_ctl.set_power(True)
    except Exception as e:
        rec['power_on'] = {'rc': -1, 'error': f'{type(e).__name__}: {e}'}
    rec.update({
        'old_notify_count': len(final), 'old_final_rx_len': len(fb),
        'old_final_rx_sha256': sha256b(fb), 'old_final_prefix': prefix_info(fb, old_payload),
    })
    return rec

async def wait_until(cap, start, nbytes, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        b, total = cap.slice_from(start)
        if len(b) >= nbytes:
            return True, b, total
        await asyncio.sleep(0.002)
    b, total = cap.slice_from(start)
    return len(b) >= nbytes, b, total

def pipe_deltas(before, after):
    out = {}
    for p in range(3):
        if p in before['pipes'] and p in after['pipes']:
            out[str(p)] = {k: after['pipes'][p][k] - before['pipes'][p][k]
                           for k in ('rx', 'peak', 'overrun', 'tx', 'drop', 'busy_timeout')}
            out[str(p)]['after_raw'] = after['pipes'][p]
    return out

def ble_tx_deltas(before, after):
    return {k: after['ble_tx'][k] - before['ble_tx'][k] for k in ('deferred', 'partial', 'resumed')}

async def run_round(state, scenario, rnd, pc, cap, uart_round_start, power_ctl):
    old_c = state['c']
    old = make_old_payload(scenario, rnd)
    new = make_new_marker(scenario, rnd)
    rd = RAW / f'S{scenario}_R{rnd}'
    rd.mkdir(parents=True, exist_ok=True)
    expected_route = {'S1': (2, 5, 2), 'S2': (2, 5, 3)}[f'S{scenario}']
    rec = {
        'event': 'round', 'scenario': f'S{scenario}', 'round': rnd, 'status': None, 'ok': False,
        'route_expected': list(expected_route),
        'old_payload_len': len(old), 'old_payload_sha256': sha256b(old),
        'new_payload_len': len(new), 'new_payload_sha256': sha256b(new),
        'old_session_conn_gen': old_c.conn_gen,
    }
    # pre-round connection quiet check
    pre_notif_count = len(old_c.raw_notifs)
    await asyncio.sleep(0.05)
    rec['pre_round_notif_count'] = len(old_c.raw_notifs) - pre_notif_count
    if rec['pre_round_notif_count'] != 0:
        rec.update({'status': 'FAIL', 'error': 'old connection not quiet before publish'})
        jwrite(rd / 'round_record.json', rec); EV.add(**rec)
        raise RoundStop('FAIL', rec['error'])

    if state.get('last_after_diag_dev_ms') is not None:
        before = await wait_fresh_diag(state['last_after_diag_dev_ms'], timeout=42.0, extra_ms=100)
    else:
        before = latest_complete_diag()
    if before is None:
        rec.update({'status': 'FAIL', 'error': 'no complete pre-round diag snapshot'})
        jwrite(rd / 'round_record.json', rec); EV.add(**rec)
        raise RoundStop('FAIL', rec['error'])
    rec['before_diag'] = {'dev_ms': before['dev_ms'], 'ble_tx': before['ble_tx'],
                          'pipes': before['pipes']}
    rec['t_round_start_ns'] = time.monotonic_ns()
    serial_round_mark = serial_size()
    u_old_start = cap.total_len()
    rec['t_publish_call_ns'] = rec['t_round_start_ns']
    # clear any pre-round uart residual in S1 checked at end; S2 ensure none
    pre_u, _ = cap.slice_from(u_old_start)
    rec['pre_old_uart_len'] = len(pre_u)
    if pre_u:
        rec.update({'status': 'FAIL', 'error': 'UART residual before old payload'})
        jwrite(rd / 'round_record.json', rec); EV.add(**rec)
        raise RoundStop('FAIL', rec['error'])
    t_pub_ns = time.monotonic_ns()
    rec['t_publish_call_ns'] = t_pub_ns
    old_c.arm_old(t_pub_ns, len(old_c.raw_notifs))
    watcher = asyncio.create_task(disconnect_watcher(old_c, old, t_pub_ns, power_ctl))
    pub_err = None
    pub_mid = None
    t_pub_done_ns = None
    try:
        def do_pub():
            t0 = time.monotonic_ns()
            mid = pc.publish(DOWN_TOPIC, old, qos=1, retain=False, timeout=5.0)
            return {'mid': mid, 't_call_ns': t0, 't_done_ns': time.monotonic_ns()}
        pub = await asyncio.to_thread(do_pub)
        pub_mid = pub['mid']; t_pub_done_ns = pub['t_done_ns']
    except Exception as e:
        pub_err = f'{type(e).__name__}: {e}'
    disc = await watcher
    rec['old_publish'] = {'mid': pub_mid, 'error': pub_err, 't_done_ns': t_pub_done_ns}
    rec['disconnect'] = disc

    # Serial subscribe-off / actual disconnect events
    ev_off = await wait_serial_event(serial_round_mark, 'data TX subscribe off', 4.0)
    ev_disc = await wait_serial_event(serial_round_mark, 'central disconnected', 4.0)
    rec['serial_sub_off_event'] = ev_off
    rec['serial_disconnect_event'] = ev_disc
    lines_mid = serial_since(serial_round_mark).splitlines()
    rec['event_order_mid'] = serial_event_order(lines_mid)

    # UART old capture (S2 complete; S1 must remain zero)
    if scenario == 2:
        ok_u, u_old_all, u_total_after = await wait_until(cap, u_old_start, 4096, 10.0)
        await asyncio.sleep(0.15)
        u_old_all, u_total_after = cap.slice_from(u_old_start)
        u_old_bytes = u_old_all[:4096]
        u_old_extra = u_old_all[4096:]
        rec['t_old_uart_ready_ns'] = time.monotonic_ns()
        rec['old_uart'] = {
            'ready': ok_u, 'received_len': len(u_old_bytes),
            'received_sha256': sha256b(u_old_bytes),
            'compare': analyze_pair(old, u_old_bytes),
            'extra_before_new_len': len(u_old_extra), 'extra_sha256': sha256b(u_old_extra),
            'capture_errors': cap.errors_copy(),
        }
    else:
        u_old_all, _ = cap.slice_from(u_old_start)
        rec['old_uart'] = {'received_len': len(u_old_all), 'sha256': sha256b(u_old_all), 'capture_errors': cap.errors_copy()}

    # Wait next diagnostic cycle after actual disconnect
    if ev_disc.get('found') and ev_disc.get('device_ms') is not None:
        after = await wait_fresh_diag(ev_disc['device_ms'], timeout=42.0, extra_ms=100)
    else:
        after = None
    if after is None:
        rec.update({'status': 'FAIL', 'error': 'no fresh diag snapshot after disconnect'})
        jwrite(rd / 'round_record.json', rec); EV.add(**rec)
        raise RoundStop('FAIL', rec['error'])
    state['last_after_diag_dev_ms'] = after['dev_ms']
    rec['after_diag'] = {'dev_ms': after['dev_ms'], 'ble_tx': after['ble_tx'], 'pipes': after['pipes']}
    rec['pipe_deltas'] = pipe_deltas(before, after)
    rec['ble_tx_deltas'] = ble_tx_deltas(before, after)
    pd = rec['pipe_deltas']
    tx1 = pd['1']['tx']; drop1 = pd['1']['drop']; busy1 = pd['1']['busy_timeout']
    rx2 = pd['2']['rx']; ov2 = pd['2']['overrun']
    # Distinguish teardown vs other errors in same window
    serial_text_now = serial_since(serial_round_mark)
    hard_errors = []
    for pat in ('notify failed', 'Guru Meditation', 'panic', 'WDT', 'rst:0x',
                'MQTT_EVENT_DISCONNECTED', 'data_pipe: stale'):
        if pat in serial_text_now:
            hard_errors.append(pat)
    rec['serial_error_markers'] = hard_errors
    rec['mqtt_pc_connected_after'] = bool(pc.client.is_connected())
    rec['disconnect_required_ok'] = bool(
        ev_disc.get('found') and disc.get('disconnect_returned') and
        not disc.get('host_is_connected_after_disconnect') and
        (disc.get('power_off') or {}).get('rc') == 0 and
        (disc.get('power_on') or {}).get('rc') == 0)
    rec['sub_off_logged'] = bool(ev_off.get('found'))
    rec['host_never_unsubscribed'] = True
    # Backlog proof criteria
    backlog_reasons = []
    if pub_err:
        backlog_reasons.append(f'old publish error: {pub_err}')
    if not rec['disconnect_required_ok']:
        backlog_reasons.append('actual disconnect not confirmed')
    if rx2 != 4096 or ov2 != 0:
        backlog_reasons.append(f'MQTT input mismatch rx2={rx2} overrun2={ov2}')
    if tx1 + drop1 != 4096 or not (tx1 < 4096 and drop1 > 0):
        backlog_reasons.append(f'BLE tx/drop lacks pending backlog tx1={tx1} drop1={drop1}')
    if busy1 != 0:
        backlog_reasons.append(f'busy_timeout delta={busy1}')
    if hard_errors:
        backlog_reasons.append(f'serial errors: {hard_errors}')
    if not ev_off.get('found'):
        backlog_reasons.append('missing device subscribe-off event')
    pre_pref = disc.get('pre_disc_prefix') or {}
    fin_pref = disc.get('old_final_prefix') or {}
    if not (0 < disc.get('pre_disc_bytes_len', 0) < 4096 and pre_pref.get('is_prefix')):
        backlog_reasons.append(f'old pre-disconnect prefix invalid len={disc.get("pre_disc_bytes_len")}')
    if not (0 < disc.get('old_final_rx_len', 0) < 4096 and fin_pref.get('is_prefix')):
        backlog_reasons.append(f'old final prefix invalid len={disc.get("old_final_rx_len")}')
    if not pc.client.is_connected():
        backlog_reasons.append('PC MQTT disconnected during round')
    if scenario == 1 and rec['old_uart']['received_len'] != 0:
        backlog_reasons.append('S1 unselected UART received bytes')
    if scenario == 2:
        ou = rec['old_uart']
        if not (ou['ready'] and ou['compare']['length_equal'] and ou['compare']['first_diff'] is None and
                ou['extra_before_new_len'] == 0):
            backlog_reasons.append('S2 old UART 4096 B incomplete or mismatch')
    rec['backlog_reasons'] = backlog_reasons
    rec['backlog_ok'] = len(backlog_reasons) == 0

    if not rec['backlog_ok']:
        rec['status'] = 'NOT_COVERED'
        rec['ok'] = False
        # Save preliminary raw/evidence before stop
        old_notifs = [x for x in old_c.raw_notifs if x['mono_ns'] >= t_pub_ns]
        save_ble_jsonl(rd / 'ble_old_notifications.jsonl', old_notifs, t_pub_ns)
        (rd / 'sent_old.bin').write_bytes(old)
        (rd / 'serial_excerpt.log').write_text('\n'.join(redact_line(l) for l in serial_text_now.splitlines()) + '\n')
        jwrite(rd / 'round_record.json', rec)
        EV.add(**rec)
        raise RoundStop('NOT_COVERED', '; '.join(backlog_reasons))

    # Reconnect new session and verify quiet window + new marker
    state['conn_gen'] += 1
    conn_gen_new = state['conn_gen']
    serial_conn_mark = serial_size()
    t_reconnect_start_ns = time.monotonic_ns()
    c_new = await open_session(state, f'S{scenario}_R{rnd}_reconnect', conn_gen_new)
    state['c'] = c_new
    ev_conn = await wait_serial_event(serial_conn_mark, 'central connected', 3.0)
    ev_on = await wait_serial_event(serial_conn_mark, 'data TX subscribe on', 3.0)
    rec['reconnect'] = {
        't_start_ns': t_reconnect_start_ns, 'new_conn_gen': conn_gen_new,
        'serial_connect_event': ev_conn, 'serial_sub_on_event': ev_on,
        'found': bool(ev_conn.get('found') and ev_on.get('found')),
    }
    await check_identity(c_new, EVCTL)
    dp_now = await get_datapipe(c_new)
    rec['route_readback_after_reconnect'] = dp_now
    rec['route_unchanged_after_reconnect'] = bool(
        dp_now.get('saved') == {'data_route_uart1': expected_route[0], 'data_route_ble': expected_route[1],
                                'data_route_mqtt': expected_route[2]} and
        dp_now.get('effective') == dp_now.get('saved') and dp_now.get('loopback') is False)
    # Quiet window: all notifications on new session before new marker must be zero
    await asyncio.sleep(3.0)
    quiet_notifs = list(c_new.raw_notifs)
    quiet_bytes = b''.join(x['data'] for x in quiet_notifs)
    rec['quiet'] = {'duration_s': 3.0, 'notify_count': len(quiet_notifs),
                    'bytes_len': len(quiet_bytes), 'bytes_sha256': sha256b(quiet_bytes),
                    'old_marker_present': bool(old[:16] in quiet_bytes or old[-16:] in quiet_bytes)}
    # New marker
    t_new_ns = time.monotonic_ns()
    rec['t_new_marker_ns'] = t_new_ns
    if scenario == 2:
        u_new_start = u_old_start + 4096
        pre_new_u, _ = cap.slice_from(u_new_start)
        rec['pre_new_uart_len'] = len(pre_new_u)
    else:
        u_new_start = cap.total_len()
        rec['pre_new_uart_len'] = cap.total_len() - u_old_start
    new_pub_err = None; new_pub_mid = None
    try:
        new_pub_mid = pc.publish(DOWN_TOPIC, new, qos=1, retain=False, timeout=5.0)
    except Exception as e:
        new_pub_err = f'{type(e).__name__}: {e}'
    rec['new_publish'] = {'mid': new_pub_mid, 'error': new_pub_err}

    deadline = time.monotonic() + 5.0
    ble_new = b''
    u_new = b''
    while time.monotonic() < deadline:
        ble_new = b''.join(x['data'] for x in c_new.raw_notifs if x['mono_ns'] >= t_new_ns)
        if scenario == 2:
            u_new, _ = cap.slice_from(u_new_start)
        if len(ble_new) >= 128 and (scenario == 1 or len(u_new) >= 128):
            break
        await asyncio.sleep(0.001)
    await asyncio.sleep(0.5)
    ble_new_notifs = [x for x in c_new.raw_notifs if x['mono_ns'] >= t_new_ns]
    ble_new = b''.join(x['data'] for x in ble_new_notifs)
    ble_new_cmp = analyze_pair(new, ble_new)
    rec['new_ble'] = {
        'notify_count': len(ble_new_notifs), 'received_len': len(ble_new),
        'received_sha256': sha256b(ble_new), 'compare': ble_new_cmp,
        'old_marker_present': bool(old[:16] in ble_new or old[-16:] in ble_new),
        'pre_new_notifs': len([x for x in c_new.raw_notifs if x['mono_ns'] < t_new_ns]),
    }
    if scenario == 2:
        u_new, _ = cap.slice_from(u_new_start)
        u_new_cmp = analyze_pair(new, u_new)
        rec['new_uart'] = {
            'received_len': len(u_new), 'received_sha256': sha256b(u_new),
            'compare': u_new_cmp,
            'old_marker_present': bool(old[:16] in u_new or old[-16:] in u_new),
        }
    else:
        u_round_all, _ = cap.slice_from(u_old_start)
        u_new = u_round_all
        rec['uart_round'] = {'received_len': len(u_round_all), 'sha256': sha256b(u_round_all)}

    # Final serial excerpt and event ordering
    serial_text = serial_since(serial_round_mark)
    serial_lines_raw = serial_text.splitlines()
    serial_lines_san = [redact_line(l) for l in serial_lines_raw]
    rec['serial_event_order'] = serial_event_order(serial_lines_raw)
    rec['serial_error_markers_final'] = [p for p in (
        'notify failed', 'Guru Meditation', 'panic', 'WDT', 'rst:0x',
        'MQTT_EVENT_DISCONNECTED') if p in serial_text]
    rec['boot_markers_in_round'] = count_boot_markers(serial_text)

    # Save raw per-round artifacts
    old_notifs = [x for x in old_c.raw_notifs if x['mono_ns'] >= t_pub_ns]
    save_ble_jsonl(rd / 'ble_old_notifications.jsonl', old_notifs, t_pub_ns)
    save_ble_jsonl(rd / 'ble_new_notifications.jsonl', ble_new_notifs, t_new_ns)
    if scenario == 2:
        save_uart_jsonl(rd / 'uart_old_segments.jsonl', cap.slice_segs(u_old_start, u_old_start + len(u_old_all)), t_pub_ns)
        save_uart_jsonl(rd / 'uart_new_segments.jsonl', cap.slice_segs(u_new_start, cap.total_len()), t_new_ns)
    else:
        save_uart_jsonl(rd / 'uart_round_segments.jsonl', cap.slice_segs(u_old_start, cap.total_len()), t_pub_ns)
    (rd / 'sent_old.bin').write_bytes(old)
    (rd / 'sent_new.bin').write_bytes(new)
    (rd / 'ble_old_received.bin').write_bytes(b''.join(x['data'] for x in old_notifs))
    (rd / 'ble_new_received.bin').write_bytes(ble_new)
    if scenario == 2:
        (rd / 'uart_old_received.bin').write_bytes(u_old_all)
        (rd / 'uart_new_received.bin').write_bytes(u_new)
    (rd / 'serial_excerpt.log').write_text('\n'.join(serial_lines_san) + '\n', encoding='utf-8')
    jwrite(rd / 'serial_events.json', {
        'event_order': rec['serial_event_order'],
        'sub_off_event': ev_off, 'disconnect_event': ev_disc,
        'connect_event': ev_conn, 'sub_on_event': ev_on,
        'error_markers': rec['serial_error_markers_final'],
        'boot_markers_in_round': rec['boot_markers_in_round'],
    })

    # Final round judgments
    fail_reasons = []
    if not rec['backlog_ok']:
        fail_reasons.extend(backlog_reasons)
    if not rec['disconnect_required_ok']:
        fail_reasons.append('disconnect confirmation failed')
    if not rec['reconnect']['found']:
        fail_reasons.append('reconnect/subscribe events missing')
    if not rec['route_unchanged_after_reconnect']:
        fail_reasons.append('route changed after reconnect')
    if rec['quiet']['bytes_len'] != 0 or rec['quiet']['old_marker_present']:
        fail_reasons.append(f'old continuation after reconnect bytes={rec["quiet"]["bytes_len"]}')
    if rec['new_ble']['pre_new_notifs'] != 0:
        fail_reasons.append('unexpected notifications before new marker')
    if not (rec['new_ble']['received_len'] == 128 and rec['new_ble']['compare']['length_equal'] and
            rec['new_ble']['compare']['first_diff'] is None and not rec['new_ble']['old_marker_present']):
        fail_reasons.append('new BLE 128 B marker mismatch')
    if new_pub_err:
        fail_reasons.append(f'new publish error: {new_pub_err}')
    if scenario == 2:
        if rec['pre_new_uart_len'] != 0:
            fail_reasons.append(f'unexpected UART bytes before new marker: {rec["pre_new_uart_len"]}')
        if not (rec['new_uart']['received_len'] == 128 and rec['new_uart']['compare']['length_equal'] and
                rec['new_uart']['compare']['first_diff'] is None and not rec['new_uart']['old_marker_present']):
            fail_reasons.append('new UART 128 B marker mismatch')
        if rec['old_uart']['extra_before_new_len'] != 0:
            fail_reasons.append('extra UART bytes after old 4096 B')
    else:
        if rec['uart_round']['received_len'] != 0:
            fail_reasons.append('S1 unselected UART received bytes')
    if rec['boot_markers_in_round'] != 0:
        fail_reasons.append('device reboot during round')
    if rec['serial_error_markers_final']:
        fail_reasons.append(f'serial errors: {rec["serial_error_markers_final"]}')
    if cap.errors_copy():
        fail_reasons.append(f'UART capture errors: {cap.errors_copy()}')

    rec['fail_reasons'] = fail_reasons
    rec['ok'] = len(fail_reasons) == 0
    rec['status'] = 'PASS' if rec['ok'] else 'FAIL'
    jwrite(rd / 'round_record.json', rec)
    EV.add(**rec)
    print(f"ROUND S{scenario}_R{rnd} status={rec['status']} old_pre={disc.get('pre_disc_bytes_len')} old_final={disc.get('old_final_rx_len')} tx1={tx1} drop1={drop1} quiet={rec['quiet']['bytes_len']} newBLE={rec['new_ble']['received_len']} UARTold={rec['old_uart'].get('received_len')} UARTnew={rec.get('new_uart', {}).get('received_len', 0)}", flush=True)
    if not rec['ok']:
        raise RoundStop(rec['status'], '; '.join(fail_reasons))
    return c_new

async def restore(state, reason):
    try:
        cc = state.get('c')
        if cc is None or not cc.cli.is_connected:
            if cc is not None:
                try: await cc.close()
                except Exception: pass
            state['conn_gen'] += 1
            cc = await open_session(state, 'restore', state['conn_gen'])
            state['c'] = cc
        # routes
        dp = await get_datapipe(cc)
        if not (dp.get('saved') == EXPECT_ROUTE_BASE and dp.get('effective') == EXPECT_ROUTE_BASE and
                dp.get('loopback') is False):
            await set_routes_ble(cc, 2, 5, 2, 'R03_restore', EVCTL)
        dp2 = await get_datapipe(cc)
        routes_ok = bool(dp2.get('saved') == EXPECT_ROUTE_BASE and dp2.get('effective') == EXPECT_ROUTE_BASE and
                         dp2.get('loopback') is False and dp2.get('mqtt_exclusive') is False)
        EVCTL.add(event='restore_routes_readback', reason=reason, datapipe=dp2, ok=routes_ok)
        # mqtt restore TB
        cf = await cc.v1('config.get', {'domains': ['mqtt']}, timeout=15)
        mq = (cf.get('data') or {}).get('mqtt') or {}
        st = await cc.v1('device.status', {}, timeout=15)
        md = (st.get('data') or {}).get('mqtt') or {}
        if not (mq.get('mqtt_backend') == 'tb_selfhost' and mq.get('mqtt_port') == 21883 and
                mq.get('mqtt_token_set') is True and md.get('connected') is True):
            rt = await restore_tb(cc)
            EVCTL.add(event='restore_tb', reason=reason, **rt)
        cf2 = await cc.v1('config.get', {'domains': ['mqtt']}, timeout=15)
        mq2 = (cf2.get('data') or {}).get('mqtt') or {}
        st2 = await cc.v1('device.status', {}, timeout=15)
        md2 = (st2.get('data') or {}).get('mqtt') or {}
        mqtt_ok = bool(mq2.get('mqtt_backend') == 'tb_selfhost' and mq2.get('mqtt_port') == 21883 and
                       mq2.get('mqtt_host') == env('IOTHUB_TB_HOST') and
                       mq2.get('mqtt_use_tls') is False and mq2.get('mqtt_token_set') is True and
                       md2.get('connected') is True)
        EVCTL.add(event='restore_mqtt_readback', reason=reason, mqtt=mask_net(mq2),
                  status_mqtt=md2, ok=mqtt_ok)
        # UART config/runtime
        cfg = await cc.v1('config.get', {'domains': ['uart']}, timeout=15)
        ua = (cfg.get('data') or {}).get('uart') or {}
        rt = await cc.v1('uart.runtime', {}, timeout=15)
        urd = rt.get('data') or {}
        uart_ok = bool(ua.get('uart_baudrate') == 115200 and ua.get('uart_data_bits') == 8 and
                       ua.get('uart_stop_bits') == 1 and str(ua.get('uart_parity')).lower() in ('0', 'none') and
                       urd.get('baudrate') == 115200 and urd.get('frame') == '8N1')
        EVCTL.add(event='restore_uart_readback', reason=reason, uart=ua,
                  runtime={k: urd.get(k) for k in ('runtime_available', 'baudrate', 'data_bits', 'stop_bits',
                                                   'parity', 'frame', 'active', 'driver_installed')}, ok=uart_ok)
        # TB shared attributes
        uuid = env('IOTHUB_TB_DEVICE_UUID', required=True)
        st_attr, attrs = tb_request('GET', f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
        attrs_ok = bool(st_attr == 200 and attrs == [])
        EVCTL.add(event='restore_tb_attrs_readback', reason=reason, http=st_attr,
                  attrs_count=len(attrs) if isinstance(attrs, list) else None, ok=attrs_ok)
        info = await cc.v1('device.info', {}, timeout=10)
        d = info.get('data') or {}
        id_ok = bool(info.get('ok') and d.get('device_id') == 'IotHub-C8E4' and
                     d.get('build_sha') == '741022d8d' and d.get('firmware') == '1.3-24485527-dirty')
        st3 = await cc.v1('device.status', {}, timeout=15)
        sd3 = st3.get('data') or {}
        no_reboot = count_boot_markers(serial_since(state['test_serial_mark'])) == 0
        ok = bool(routes_ok and mqtt_ok and uart_ok and attrs_ok and id_ok and no_reboot)
        EVCTL.add(event='restore_done', reason=reason, ok=ok, identity_ok=id_ok,
                  no_reboot_since_test_start=no_reboot, uptime_ms=sd3.get('uptime_ms'),
                  reset_reason=sd3.get('reset_reason'))
        return ok
    except Exception as e:
        EVCTL.add(event='restore_error', reason=reason, error=f'{type(e).__name__}: {e}')
        return False

async def main():
    state = {'c': None, 'conn_gen': 0, 'test_serial_mark': None}
    uart = None; cap = None; pc = None; power_ctl = None
    overall_ok = False; stop_status = None; restore_ok = False
    try:
        # Baseline before any test data
        state['test_serial_mark'] = serial_size()
        session_state = state
        uart = Uart(env('IOTHUB_UART_PORT', '/dev/ttyUSB1'))
        uart.configure(115200, 8, 'none', 1)
        if int(uart.ser.baudrate) != 115200 or uart.ser.bytesize != 8 or uart.ser.parity != 'N' or uart.ser.stopbits != 1:
            raise RuntimeError('host UART configuration mismatch')
        await asyncio.to_thread(uart.flush_input)
        cap = UartCapture(uart); cap.start(); await asyncio.sleep(0.3)
        pre_u, _ = cap.slice_from(0)
        EVCTL.add(event='uart_capture_ready', pre_len=len(pre_u), pre_sha256=sha256b(pre_u),
                  errors=cap.errors_copy())
        if pre_u:
            raise RuntimeError(f'UART capture residual {len(pre_u)} bytes')

        power_ctl = AdapterPower()
        adapter_path = await power_ctl.open()
        EVCTL.add(event='adapter_power_control', adapter_path=adapter_path)
        state['conn_gen'] = 1
        serial_conn_mark = serial_size()
        c = await open_session(state, 'initial', 1)
        state['c'] = c
        ev_conn = await wait_serial_event(serial_conn_mark, 'central connected', 3.0)
        ev_on = await wait_serial_event(serial_conn_mark, 'data TX subscribe on', 3.0)
        EVCTL.add(event='initial_ble_events', connect=ev_conn, sub_on=ev_on)
        await check_identity(c, EVCTL)
        st0 = await c.v1('device.status', {}, timeout=15)
        sd0 = st0.get('data') or {}
        cfg0 = await c.v1('config.get', {'domains': ['datapipe', 'uart', 'mqtt', 'network']}, timeout=20)
        dc0 = cfg0.get('data') or {}
        dp0 = dc0.get('datapipe') or {}; ua0 = dc0.get('uart') or {}; mq0 = dc0.get('mqtt') or {}
        if not (dp0.get('saved') == EXPECT_ROUTE_BASE and dp0.get('effective') == EXPECT_ROUTE_BASE and
                dp0.get('loopback') is False):
            raise RuntimeError(f'baseline route mismatch: {dp0}')
        EVCTL.add(event='test_start_baseline', uptime_ms=sd0.get('uptime_ms'),
                  reset_reason=sd0.get('reset_reason'), ble=sd0.get('ble'),
                  datapipe=dp0, uart=ua0, mqtt=mask_net(mq0), mqtt_status=mask_net(sd0.get('mqtt') or {}),
                  network_selected={k: (dc0.get('network') or {}).get(k) for k in (
                      'net_mode', 'sta_use_static', 'sta_static_ip', 'sta_static_gateway',
                      'sta_static_netmask', 'sta_static_dns1', 'sta_static_dns2')})
        if c.raw_notifs:
            raise RuntimeError(f'pre-test BLE DATA residual: {len(c.raw_notifs)}')
        # custom MQTT switch
        sw = await ensure_custom(c, 'R03_custom')
        EVCTL.add(event='custom_backend_switch', **sw)
        # wait for serial MQTT connected line if possible
        await asyncio.sleep(0.8)
        sw_lines = [redact_line(l) for l in serial_since(state['test_serial_mark']).splitlines()
                    if 'Starting MQTT' in l or 'MQTT connected' in l]
        EVCTL.add(event='custom_backend_serial', lines=sw_lines[-4:])
        pc = DiagMqttPc(env('IOTHUB_CUSTOM_HOST', required=True), int(env('IOTHUB_CUSTOM_PORT', '1883')), name='r03dev')
        pc.connect(8)
        sub = pc.subscribe(UP_TOPIC, 1, 5)
        await asyncio.sleep(0.5)
        pre_up = [m for m in pc.snapshot() if m['topic'] == UP_TOPIC]
        EVCTL.add(event='mqtt_pc_ready', suback=sub, pre_up_count=len(pre_up),
                  connected=bool(pc.client.is_connected()))
        if not (sub and all(isinstance(x, int) and 0 <= x <= 2 for x in sub) and not pre_up):
            raise RuntimeError('custom MQTT preflight residual/suback failed')
        await asyncio.sleep(0.2)
        if c.raw_notifs:
            raise RuntimeError('BLE DATA residual after custom switch')
        if cap.total_len() != 0:
            raise RuntimeError('UART residual after setup')

        # S1: route baseline 2/5/2, three consecutive rounds
        EVCTL.add(event='scenario_start', scenario='S1', route=[2, 5, 2], ts=time.time())
        for rnd in (1, 2, 3):
            c = await run_round(state, 1, rnd, pc, cap, 0, power_ctl)
        EVCTL.add(event='scenario_done', scenario='S1', rounds=3, status='PASS')
        # S2: route 2/5/3, three consecutive rounds
        c = state['c']
        await set_routes_ble(c, 2, 5, 3, 'R03_S2_route_2_5_3', EVCTL)
        EVCTL.add(event='scenario_start', scenario='S2', route=[2, 5, 3], ts=time.time())
        for rnd in (1, 2, 3):
            c = await run_round(state, 2, rnd, pc, cap, 0, power_ctl)
        EVCTL.add(event='scenario_done', scenario='S2', rounds=3, status='PASS')
        overall_ok = True
        stop_status = 'PASS'
    except RoundStop as e:
        stop_status = e.status
        EVCTL.add(event='round_stop', status=e.status, reason=e.reason)
        print('ROUND_STOP', e.status, e.reason, flush=True)
    except Exception as e:
        stop_status = 'FAIL'
        EVCTL.add(event='exception', error=f'{type(e).__name__}: {e}', traceback=traceback.format_exc())
        print('EXCEPTION', type(e).__name__, str(e)[:400], flush=True)
        traceback.print_exc()
    finally:
        if cap is not None:
            try: cap.stop()
            except Exception: pass
        if uart is not None:
            try: uart.close()
            except Exception: pass
        if power_ctl is not None:
            try:
                pr = await power_ctl.set_power(True)
                EVCTL.add(event='adapter_power_final_restore', **pr)
            except Exception as e:
                EVCTL.add(event='adapter_power_final_restore_error', error=f'{type(e).__name__}: {e}')
            power_ctl.close()
        restore_ok = await restore(state, stop_status or 'unknown')
        if pc is not None:
            try: pc.close()
            except Exception: pass
        if state.get('c') is not None:
            try: await state['c'].close()
            except Exception: pass
    summary = {
        'event': 'summary', 'overall_ok': bool(overall_ok and restore_ok),
        'stop_status': stop_status, 'restore_ok': restore_ok,
        'rounds': EV.dump(), 'ts': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
    }
    jwrite(ROOT / 'evidence/result_summary.json', summary)
    EVCTL.add(event='summary', overall_ok=summary['overall_ok'], stop_status=stop_status,
              restore_ok=restore_ok)
    print(json.dumps({'overall_ok': summary['overall_ok'], 'stop_status': stop_status,
                      'restore_ok': restore_ok}, ensure_ascii=False), flush=True)
    return bool(overall_ok and restore_ok)

ok = asyncio.run(main())
sys.exit(0 if ok else 2)
