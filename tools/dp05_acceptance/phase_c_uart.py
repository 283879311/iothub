import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dp05lib import *
from bleak import BleakClient

EVENT = Evidence(evidence_path('phase_c_uart.jsonl'), reset=True)

async def open_sess():
    return await open_session(timeout=8)

async def reconnect_after_reboot(old_c, max_wait=25.0):
    t0 = time.time()
    while time.time() - t0 < 5.0 and old_c.cli.is_connected:
        await asyncio.sleep(0.1)
    try: await old_c.close()
    except Exception: pass
    deadline = time.time() + max_wait
    last = None
    while time.time() < deadline:
        try:
            cli = BleakClient(env_addr(), timeout=3)
            await cli.connect()
            c = BleClient(cli, env_addr() or cli.address)
            await cli.start_notify(CMD_TX, c._on_cmd)
            await cli.start_notify(DATA_TX, c._on_data)
            await asyncio.sleep(0.15)
            await c.login()
            return c
        except Exception as e:
            last = e
            await asyncio.sleep(0.3)
    raise RuntimeError(f'reconnect after reboot failed: {last}')

async def data_bidir(c, uart, name, baud, bits, parity, stop, seven_bit):
    # route UART1 <-> BLE
    await set_routes(c, 2, 1, 0, EVENT, name + '_datapath')
    results = {}
    # U2B
    size = 64
    p = make_payload(size, f'{name}|U2B|', seed=f'{name}-u2b', seven_bit=seven_bit)
    c.clear_data(); uart.flush_input()
    uart.write(p)
    got = await c.wait_data(size, timeout=2.5, settle=0.08)
    extra = uart.read_for(0.05)
    ok_u = (got == p and len(extra) == 0)
    results['u2b'] = {'ok': ok_u, 'sent_len': len(p), 'got_len': len(got), 'sent_sha256': sha256(p), 'got_sha256': sha256(got), 'extra_uart': len(extra)}
    # B2U
    p2 = make_payload(size, f'{name}|B2U|', seed=f'{name}-b2u', seven_bit=seven_bit)
    uart.flush_input(); c.clear_data()
    await c.data_write(p2, chunk=64, response=True)
    got2 = uart.read_exact(size, timeout=2.5, settle=0.05)
    await asyncio.sleep(0.05)
    extra2 = c.take_data()
    ok_b = (got2 == p2 and len(extra2) == 0)
    results['b2u'] = {'ok': ok_b, 'sent_len': len(p2), 'got_len': len(got2), 'sent_sha256': sha256(p2), 'got_sha256': sha256(got2), 'extra_ble': len(extra2)}
    return results

async def run_c01(name, baud, bits, parity, stop, entry):
    c = await open_sess()
    st0 = await c.v1('device.status', {}, timeout=15)
    d0 = st0.get('data', {})
    pre_uptime = d0.get('uptime_ms')
    pre_reset = d0.get('reset_reason')
    patch = {
        'uart_baudrate': baud,
        'uart_data_bits': bits,
        'uart_stop_bits': stop,
        'uart_parity_mode': parity,
    }
    r = await c.v1('config.set', {'patch': patch}, timeout=15)
    data = r.get('data') or {}
    set_ok = bool(r.get('ok') and data.get('effect') == 'reboot' and data.get('saved') is True
                  and data.get('applied') is False and data.get('restart_required') is True)
    print(name, 'set:', 'OK' if set_ok else 'BAD', json.dumps(mask(r)))
    # wait for reboot + reconnect
    c2 = await reconnect_after_reboot(c)
    st1 = await c2.v1('device.status', {}, timeout=15)
    d1 = st1.get('data', {})
    post_uptime = d1.get('uptime_ms')
    rebooted = (post_uptime is not None and pre_uptime is not None and post_uptime < pre_uptime)
    info = await c2.v1('device.info', {})
    cfg = await get_uart_config(c2)
    rt = await get_uart_runtime(c2)
    frame = f"{bits}{parity[0].upper()}{stop}"
    match, reason = uart_matches_saved_active(cfg, rt.get('active'), baud, bits, parity, stop, frame)
    rt_ok = bool(rt.get('runtime_available') and rt.get('driver_installed') and rt.get('active') and match and rt.get('last_apply_error') == '')
    # configure adapter and test
    uart = Uart(env_uart_port())
    cfg_err = None
    data_res = {}
    try:
        uart.configure(baud, bits, parity, stop)
        data_res = await data_bidir(c2, uart, name, baud, bits, parity, stop, bits == 7)
    except Exception as e:
        cfg_err = f'{type(e).__name__}: {e}'
    finally:
        uart.close()
    data_ok = bool(data_res) and all(v.get('ok') for v in data_res.values())
    ok = bool(set_ok and rebooted and cfg == {
        'uart_baudrate': baud, 'uart_data_bits': bits, 'uart_stop_bits': stop,
        'uart_parity_mode': parity, 'uart_rx_gpio': 18, 'uart_tx_gpio': 17
    } and rt_ok and data_ok)
    rec = {
        'event': 'C01', 'name': name, 'entry_expected': entry, 'entry_actual': 'ble',
        'mqtt_entry': 'BLOCKED' if entry == 'mqtt' else None,
        'ok': ok, 'set_ok': set_ok, 'rebooted': rebooted,
        'pre_uptime_ms': pre_uptime, 'post_uptime_ms': post_uptime,
        'pre_reset_reason': pre_reset, 'post_reset_reason': d1.get('reset_reason'),
        'config_set': mask(r), 'device_info': mask(info),
        'uart_config': cfg, 'uart_runtime': mask(rt), 'active_match': match, 'active_reason': reason,
        'rt_ok': rt_ok, 'data': data_res, 'data_ok': data_ok, 'serial_error': cfg_err,
    }
    EVENT.add(**rec)
    print(name, '=>', 'PASS' if ok else 'FAIL', 'rebooted', rebooted, 'rt', rt_ok, reason, 'data', data_ok, 'cfg_err', cfg_err)
    await c2.close()
    return ok

async def run_c02():
    out = {}
    c = await open_sess()
    base_cfg = await get_uart_config(c)
    base_dp = await get_datapipe(c)
    st0 = await c.v1('device.status', {}, timeout=15)
    up0 = st0.get('data', {}).get('uptime_ms')
    EVENT.add(event='C02_baseline', uart=base_cfg, datapipe=base_dp, uptime_ms=up0)
    cases = [
        ('baud_zero', {'uart_baudrate': 0}),
        ('data_bits_9', {'uart_data_bits': 9}),
        ('stop_bits_3', {'uart_stop_bits': 3}),
        ('parity_unsupported', {'uart_parity_mode': 'mark'}),
        ('baud_fraction', {'uart_baudrate': 9600.5}),
        ('mixed_route_uart_bad', {'data_route_uart1': 6, 'data_route_ble': 0, 'data_route_mqtt': 1, 'uart_baudrate': 0}),
    ]
    all_ok = True
    for name, patch in cases:
        r = await c.v1('config.set', {'patch': patch}, timeout=15)
        err = ((r.get('error') or {}).get('code') if isinstance(r.get('error'), dict) else r.get('error'))
        cfg = await get_uart_config(c)
        dp = await get_datapipe(c)
        ok_err = (r.get('ok') is False and err == 'invalid_argument')
        ok_cfg = (cfg == base_cfg and dp == base_dp)
        ok = bool(ok_err and ok_cfg and c.cli.is_connected)
        all_ok &= ok
        EVENT.add(event='C02_case', name=name, patch=patch, response=mask(r), error_code=err,
                  config_unchanged=(cfg == base_cfg), datapipe_unchanged=(dp == base_dp), ok=ok)
        print('C02', name, '=>', 'PASS' if ok else 'FAIL', 'code', err)
    # no reboot check after 2.5s
    await asyncio.sleep(2.5)
    st1 = await c.v1('device.status', {}, timeout=15)
    up1 = st1.get('data', {}).get('uptime_ms')
    no_reboot = bool(c.cli.is_connected and up0 is not None and up1 is not None and up1 > up0 + 2000)
    EVENT.add(event='C02_no_reboot', up0=up0, up1=up1, connected=c.cli.is_connected, ok=no_reboot)
    print('C02 no reboot:', 'PASS' if no_reboot else 'FAIL', up0, '->', up1)
    all_ok &= no_reboot
    # duplicate same config: should not restart
    patch_same = {
        'uart_baudrate': base_cfg['uart_baudrate'],
        'uart_data_bits': base_cfg['uart_data_bits'],
        'uart_stop_bits': base_cfg['uart_stop_bits'],
        'uart_parity_mode': base_cfg['uart_parity_mode'],
    }
    st2 = await c.v1('device.status', {}, timeout=15)
    up2 = st2.get('data', {}).get('uptime_ms')
    r = await c.v1('config.set', {'patch': patch_same}, timeout=15)
    d = r.get('data') or {}
    dup_ok = bool(r.get('ok') and d.get('effect') == 'none' and d.get('saved') is True
                  and d.get('applied') is True and d.get('restart_required') is False)
    await asyncio.sleep(2.5)
    st3 = await c.v1('device.status', {}, timeout=15)
    up3 = st3.get('data', {}).get('uptime_ms')
    still_ok = bool(c.cli.is_connected and up2 is not None and up3 is not None and up3 > up2 + 2000)
    EVENT.add(event='C02_duplicate', patch=patch_same, response=mask(r), duplicate_ok=dup_ok,
              no_reboot_ok=still_ok, up2=up2, up3=up3, ok=bool(dup_ok and still_ok))
    print('C02 duplicate same config:', 'PASS' if (dup_ok and still_ok) else 'FAIL', json.dumps(mask(r)))
    all_ok &= dup_ok and still_ok
    await c.close()
    out['C02'] = all_ok
    return all_ok

async def main():
    res = {}
    cases = [
        ('C01-1', 9600, 8, 'none', 1, 'ble'),
        ('C01-2', 19200, 8, 'none', 1, 'mqtt'),
        ('C01-3', 38400, 8, 'even', 1, 'ble'),
        ('C01-4', 57600, 8, 'odd', 1, 'mqtt'),
        ('C01-5', 9600, 7, 'even', 1, 'ble'),
        ('C01-6', 19200, 8, 'none', 2, 'mqtt'),
        ('C01-7', 115200, 8, 'none', 1, 'ble'),
    ]
    for name, baud, bits, parity, stop, entry in cases:
        res[name] = await run_c01(name, baud, bits, parity, stop, entry)
    res['C02'] = await run_c02()
    EVENT.add(event='summary', phase='C', results=res)
    print('SUMMARY', json.dumps(res))

if __name__ == "__main__":
    asyncio.run(main())
