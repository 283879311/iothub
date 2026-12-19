import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dp05lib import *
from bleak import BleakClient

EVENT = Evidence(evidence_path('phase_f_local.jsonl'), reset=True)

async def open_sess():
    return await open_session(timeout=8)

async def reconnect(max_wait=15):
    deadline=time.time()+max_wait; last=None
    while time.time()<deadline:
        try:
            return await open_sess()
        except Exception as e:
            last=e; await asyncio.sleep(0.4)
    raise RuntimeError(f'reconnect failed: {last}')

async def f03():
    out = {}
    c = await open_sess()
    try:
        await set_routes(c, 2,5,2, EVENT, 'F03_saved')
        r = await c.v1('data.loopback', {'enabled': True}, timeout=15)
        dp = await get_datapipe(c)
        loop_set = bool(r.get('ok') and (r.get('data') or {}).get('loopback') is True
                        and dp['loopback'] is True
                        and dp['effective'] == {'data_route_uart1':1,'data_route_ble':2,'data_route_mqtt':4})
        EVENT.add(event='F03_loopback_enable', response=mask(r), datapipe=dp, ok=loop_set)
        uart = Uart(env_uart_port()); uart.configure(115200,8,'none',1)
        # BLE self-loop
        p1 = make_payload(64, 'F03|BLE|', seed='f03ble')
        c.clear_data(); await c.data_write(p1, chunk=64)
        got1 = await c.wait_data(64, timeout=2.0, settle=0.05)
        ble_loop = (got1 == p1)
        # UART self-loop
        p2 = make_payload(64, 'F03|UART|', seed='f03uart')
        uart.flush_input(); uart.write(p2)
        got2 = uart.read_exact(64, timeout=2.0, settle=0.05)
        uart_loop = (got2 == p2)
        EVENT.add(event='F03_self_loop', ble_ok=ble_loop, uart_ok=uart_loop,
                  ble_sent=len(p1), ble_got=len(got1), uart_sent=len(p2), uart_got=len(got2))
        # abrupt disconnect while loopback on
        await c.close()
        await asyncio.sleep(0.5)
        c2 = await reconnect()
        dp2 = await get_datapipe(c2)
        restored = bool(dp2['loopback'] is False and dp2['effective'] == dp2['saved'] == {
            'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2})
        EVENT.add(event='F03_after_disconnect', datapipe=dp2, restored=restored)
        # saved routes work: BLE->UART and UART->BLE
        p3 = make_payload(64, 'F03|RST-B|', seed='f03rstb')
        uart.flush_input(); c2.clear_data()
        await c2.data_write(p3, chunk=64)
        got3 = uart.read_exact(64, timeout=2.0, settle=0.05)
        extra_b = c2.take_data()
        b2u_ok = (got3 == p3 and len(extra_b)==0)
        p4 = make_payload(64, 'F03|RST-U|', seed='f03rstu')
        c2.clear_data(); uart.flush_input(); uart.write(p4)
        got4 = await c2.wait_data(64, timeout=2.0, settle=0.05)
        extra_u = uart.read_for(0.05)
        u2b_ok = (got4 == p4 and len(extra_u)==0)
        EVENT.add(event='F03_routes_after_restore', b2u_ok=b2u_ok, u2b_ok=u2b_ok,
                  b2u_got=len(got3), u2b_got=len(got4))
        out = {'loop_set': loop_set, 'ble_self_loop': ble_loop, 'uart_self_loop': uart_loop,
               'restored': restored, 'b2u_ok': b2u_ok, 'u2b_ok': u2b_ok}
        out['ok'] = all(out.values())
        uart.close(); await c2.close()
    finally:
        try: await c.close()
        except Exception: pass
    EVENT.add(event='F03_result', **out)
    print('F03', json.dumps(out))
    return out['ok']

async def f04():
    out = {}
    c = await open_sess()
    try:
        await set_routes(c, 0,0,1, EVENT, 'F04_exclusive')
        dp = await get_datapipe(c)
        exc = bool(dp['mqtt_exclusive'] is True)
        uart = Uart(env_uart_port()); uart.configure(115200,8,'none',1)
        uart.flush_input()
        r1 = await c.v1('uart.send', {'encoding':'hex','data':'AA550102'}, timeout=15)
        code1 = ((r1.get('error') or {}).get('code') if isinstance(r1.get('error'), dict) else r1.get('error'))
        got_u1 = uart.read_for(0.5)
        guard1 = bool(r1.get('ok') is False and code1 == 'guard_rejected' and len(got_u1)==0)
        EVENT.add(event='F04_guard', response=mask(r1), error_code=code1, uart_bytes=len(got_u1), ok=guard1)
        # loopback active still rejected
        lr = await c.v1('data.loopback', {'enabled': True}, timeout=15)
        r2 = await c.v1('uart.send', {'encoding':'hex','data':'AA550102'}, timeout=15)
        code2 = ((r2.get('error') or {}).get('code') if isinstance(r2.get('error'), dict) else r2.get('error'))
        got_u2 = uart.read_for(0.5)
        guard2 = bool(code2 == 'guard_rejected' and len(got_u2)==0)
        lr2 = await c.v1('data.loopback', {'enabled': False}, timeout=15)
        EVENT.add(event='F04_guard_loopback', response=mask(r2), error_code=code2, uart_bytes=len(got_u2), ok=guard2)
        # restore routes and verify BLE direct write works
        await set_routes(c, 2,5,2, EVENT, 'F04_restore')
        uart.flush_input()
        r3 = await c.v1('uart.send', {'encoding':'hex','data':'AA550102'}, timeout=15)
        got_u3 = uart.read_for(0.6)
        direct_ok = bool(r3.get('ok') and (r3.get('data') or {}).get('sent') == 4 and got_u3 == bytes.fromhex('AA550102'))
        EVENT.add(event='F04_direct_after_restore', response=mask(r3), uart_bytes=len(got_u3), uart_hex=brief(got_u3), ok=direct_ok)
        out = {'exclusive': exc, 'guard_rejected': guard1, 'guard_in_loopback': guard2, 'direct_after_restore': direct_ok}
        out['ok'] = all(out.values())
        uart.close(); await c.close()
    finally:
        try: await c.close()
        except Exception: pass
    EVENT.add(event='F04_result', **out)
    print('F04', json.dumps(out))
    return out['ok']

async def f05():
    c = await open_sess()
    try:
        await set_routes(c, 2,0,0, EVENT, 'F05_before')
        uart = Uart(env_uart_port()); uart.configure(115200,8,'none',1)
        c.clear_data(); uart.flush_input()
        p = make_payload(2048, 'F05|STALE|', seed='f05')
        t0 = time.time()
        uart.write(p)
        # immediately switch: UART source off, BLE source -> UART
        r = await c.v1('config.set', {'patch': {'data_route_uart1':0,'data_route_ble':1,'data_route_mqtt':0}}, timeout=15)
        dt = time.time() - t0
        dp = await get_datapipe(c)
        await asyncio.sleep(0.8)
        ble_bytes = c.take_data()
        uart_bytes = uart.read_for(1.0)
        ok = bool(r.get('ok') and dp['saved'] == {'data_route_uart1':0,'data_route_ble':1,'data_route_mqtt':0}
                  and dp['effective'] == dp['saved'] and len(uart_bytes) == 0)
        rec = {'send_len': len(p), 'switch_delay_s': round(dt,3), 'ble_received_len': len(ble_bytes),
               'ble_received_is_prefix': p.startswith(ble_bytes) if len(ble_bytes) <= len(p) else False,
               'uart_received_len': len(uart_bytes), 'datapipe': dp, 'response': mask(r), 'ok': ok}
        EVENT.add(event='F05_switch', **rec)
        print('F05', json.dumps(rec))
        uart.close(); await c.close()
        return ok
    finally:
        try: await c.close()
        except Exception: pass

async def main():
    res = {}
    res['F03'] = await f03()
    await asyncio.sleep(0.5)
    res['F04'] = await f04()
    await asyncio.sleep(0.5)
    res['F05'] = await f05()
    res['F06'] = 'NOT_COVERED'
    EVENT.add(event='F06', result='NOT_COVERED', reason='v1 API exposes no data_pipe partial-notify stats')
    res['F09'] = 'COVERED_BY_C01'
    res['F10'] = 'NOT_COVERED'
    EVENT.add(event='F10', result='NOT_COVERED', reason='no controlled power-cycle mechanism on this host')
    res['F01'] = res['F02'] = res['F07'] = res['F08'] = 'BLOCKED'
    EVENT.add(event='summary', phase='F', results=res)
    print('SUMMARY', json.dumps(res))

if __name__ == "__main__":
    asyncio.run(main())
