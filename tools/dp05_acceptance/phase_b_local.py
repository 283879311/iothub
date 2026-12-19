import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dp05lib import *

EVENT = Evidence(evidence_path('phase_b_local.jsonl'), reset=True)

async def open_sess():
    return await open_session(timeout=8)

async def block(name, route_tuple, direction, size, rounds, segmented=False):
    c = await open_sess()
    try:
        await set_routes(c, *route_tuple, EVENT, name)
        uart = Uart(env_uart_port()); uart.configure(115200,8,'none',1)
        all_ok = True
        for r in range(rounds):
            tag = f"{name}|R{r:02d}|"
            p = make_payload(size, tag, seed=f'{name}-{size}-{r}')
            t0=time.time()
            if direction == 'u2b':
                c.clear_data(); uart.flush_input()
                if segmented and size > 256:
                    for off in range(0, size, 256):
                        uart.write(p[off:off+256])
                        await asyncio.sleep(0.03)
                else:
                    uart.write(p)
                got = await c.wait_data(size, timeout=max(2.0, size/1200+1), settle=0.08)
                extra = uart.read_for(0.03)
                non_sel = len(extra)
            else:
                uart.flush_input(); c.clear_data()
                await c.data_write(p, chunk=240, response=True)
                got = uart.read_exact(size, timeout=max(2.0, size/1000+1), settle=0.05)
                await asyncio.sleep(0.05)
                extra = c.take_data()
                non_sel = len(extra)
            ok = (got == p and non_sel == 0)
            rec = {'event':'round','test':name,'route':list(route_tuple),'direction':direction,'size':size,'round':r,
                   'segmented':segmented,'ok':ok,'sent_len':len(p),'sent_sha256':sha256(p),
                   'got_len':len(got),'got_sha256':sha256(got),'non_selected_bytes':non_sel,
                   'elapsed_s':round(time.time()-t0,3)}
            if not ok:
                d = next((i for i,(a,b) in enumerate(zip(p, got)) if a!=b), min(len(p), len(got)))
                rec.update({'first_diff':d,'sent_head':brief(p),'got_head':brief(got),'session_age_s':round(time.time()-t0,3)})
            EVENT.add(**rec)
            if not ok:
                print('FAIL', name, direction, size, r, 'got', len(got), 'non_sel', non_sel, 'diff', rec.get('first_diff'))
                all_ok = False
                break
        if all_ok:
            print('PASS', name, direction, size, f'{rounds} rounds', 'seg' if segmented else '')
        uart.close()
        return all_ok
    finally:
        await c.close()

async def special_non_selected(name, route_tuple, source):
    c = await open_sess()
    try:
        await set_routes(c, *route_tuple, EVENT, name)
        uart = Uart(env_uart_port()); uart.configure(115200,8,'none',1)
        c.clear_data(); uart.flush_input()
        p = make_payload(64, f'{name}-NS', seed=f'ns-{name}')
        if source == 'BLE':
            await c.data_write(p)
            await asyncio.sleep(0.4)
            ble = c.take_data(); u = uart.read_for(0.05)
        else:
            uart.write(p); await asyncio.sleep(0.4)
            ble = c.take_data(); u = uart.read_for(0.05)
        ok = len(ble)==0 and len(u)==0
        EVENT.add(event='non_selected', test=name, source=source, ble_bytes=len(ble), uart_bytes=len(u), ok=ok)
        print('non-selected', name, source, 'PASS' if ok else 'FAIL', len(ble), len(u))
        uart.close()
        return ok
    finally:
        await c.close()

async def all_off():
    c = await open_sess()
    try:
        await set_routes(c, 0,0,0, EVENT, 'B01-12')
        uart = Uart(env_uart_port()); uart.configure(115200,8,'none',1)
        c.clear_data(); uart.flush_input()
        uart.write(make_payload(128, 'B01-12-U', seed='offu'))
        await asyncio.sleep(0.4)
        bu = c.take_data(); ue = uart.read_for(0.05)
        await c.data_write(make_payload(128, 'B01-12-B', seed='offb'))
        await asyncio.sleep(0.4)
        bb = c.take_data(); ub = uart.read_for(0.05)
        ok = all(len(x)==0 for x in (bu, ue, bb, ub))
        EVENT.add(event='all_off', test='B01-12', ble_from_u=len(bu), uart_echo=len(ue), ble_from_b=len(bb), uart_from_b=len(ub), ok=ok)
        print('B01-12 all off:', 'PASS' if ok else 'FAIL')
        uart.close()
        return ok
    finally:
        await c.close()

async def main():
    res = {}
    # B01-1
    ok = True
    ok &= await block('B01-1_U2B', (2,0,0), 'u2b', 20, 10)
    ok &= await block('B01-1_U2B', (2,0,0), 'u2b', 256, 10)
    ok &= await block('B01-1_U2B', (2,0,0), 'u2b', 600, 10)
    ok &= await special_non_selected('B01-1', (2,0,0), 'BLE')
    res['B01-1'] = ok
    # B01-2
    ok = True
    ok &= await block('B01-2_B2U', (0,1,0), 'b2u', 20, 10)
    ok &= await block('B01-2_B2U', (0,1,0), 'b2u', 256, 10)
    ok &= await block('B01-2_B2U', (0,1,0), 'b2u', 600, 10)
    ok &= await special_non_selected('B01-2', (0,1,0), 'UART')
    res['B01-2'] = ok
    # B01-7 bidirectional
    ok = True
    ok &= await block('B01-7_U2B', (2,1,0), 'u2b', 20, 10)
    ok &= await block('B01-7_B2U', (2,1,0), 'b2u', 20, 10)
    ok &= await block('B01-7_U2B', (2,1,0), 'u2b', 256, 10)
    ok &= await block('B01-7_B2U', (2,1,0), 'b2u', 256, 10)
    ok &= await block('B01-7_U2B', (2,1,0), 'u2b', 600, 10)
    ok &= await block('B01-7_B2U', (2,1,0), 'b2u', 600, 10)
    res['B01-7'] = ok
    res['B01-12'] = await all_off()
    # B02 extended
    ok = True
    ok &= await block('B02_U2B', (2,0,0), 'u2b', 1024, 10, segmented=True)
    ok &= await block('B02_U2B', (2,0,0), 'u2b', 2048, 3, segmented=True)
    ok &= await block('B02_U2B', (2,0,0), 'u2b', 4096, 2, segmented=True)
    ok &= await block('B02_U2B', (2,0,0), 'u2b', 4096, 1, segmented=True)
    res['B02_U2B'] = ok
    ok = True
    ok &= await block('B02_B2U', (0,1,0), 'b2u', 1024, 10)
    ok &= await block('B02_B2U', (0,1,0), 'b2u', 2048, 3)
    ok &= await block('B02_B2U', (0,1,0), 'b2u', 4096, 2)
    ok &= await block('B02_B2U', (0,1,0), 'b2u', 4096, 1)
    res['B02_B2U'] = ok
    res['mqtt_directions'] = 'BLOCKED'
    res['route_change_via_mqtt_rpc'] = 'BLOCKED'
    EVENT.add(event='summary', phase='B', results=res)
    print('SUMMARY', json.dumps(res))

asyncio.run(main())
