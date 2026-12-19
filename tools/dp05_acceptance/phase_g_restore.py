import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dp05lib import *
EVENT=Evidence(evidence_path('phase_g_restore.jsonl'), reset=True)

async def reconnect_after_reboot(old_c, max_wait=25.0):
    t0=time.time()
    while time.time()-t0 < 5 and old_c.cli.is_connected:
        await asyncio.sleep(0.1)
    try: await old_c.close()
    except Exception: pass
    from bleak import BleakClient
    deadline=time.time()+max_wait; last=None
    while time.time()<deadline:
        try:
            cli=BleakClient(env_addr(), timeout=3); await cli.connect()
            c=BleClient(cli, env_addr() or cli.address)
            await cli.start_notify(CMD_TX, c._on_cmd)
            await cli.start_notify(DATA_TX, c._on_data)
            await asyncio.sleep(0.15)
            await c.login()
            return c
        except Exception as e:
            last=e; await asyncio.sleep(0.3)
    raise RuntimeError(f'reconnect failed: {last}')

async def main():
    c=await BleClient.connect(timeout=8,address=ADDR); await c.login()
    # 1) restore UART 115200 8N1 if needed
    uc=await get_uart_config(c)
    restore_uart_set=None
    if not (uc.get('uart_baudrate')==115200 and uc.get('uart_data_bits')==8 and uc.get('uart_stop_bits')==1 and uc.get('uart_parity_mode')=='none'):
        restore_uart_set=await c.v1('config.set', {'patch':{'uart_baudrate':115200,'uart_data_bits':8,'uart_stop_bits':1,'uart_parity_mode':'none'}}, timeout=15)
        c=await reconnect_after_reboot(c)
    # 2) disable loopback if on
    dp=await get_datapipe(c)
    loop_off=None
    if dp['loopback']:
        loop_off=await c.v1('data.loopback', {'enabled':False}, timeout=15)
    # 3) restore saved routes to originals (2,5,2)
    dp=await get_datapipe(c)
    route_set=None
    if dp['saved'] != {'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}:
        route_set=await c.v1('config.set', {'patch':{'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}}, timeout=15)
    # final verify
    info=await c.v1('device.info',{})
    st=await c.v1('device.status',{},timeout=15)
    cfg=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network','bluetooth']},timeout=20)
    rt=await get_uart_runtime(c)
    dp=await get_datapipe(c)
    uart_cfg=await get_uart_config(c)
    mqtt=cfg.get('data',{}).get('mqtt',{})
    net=cfg.get('data',{}).get('network',{})
    exp_mqtt={'mqtt_backend': os.environ.get('DP05_EXPECT_MQTT_BACKEND','tb_selfhost'),
              'mqtt_host': os.environ.get('DP05_EXPECT_MQTT_HOST','139.9.93.245'),
              'mqtt_port': int(os.environ.get('DP05_EXPECT_MQTT_PORT','21883')),
              'mqtt_use_tls': os.environ.get('DP05_EXPECT_MQTT_TLS','0') == '1',
              'mqtt_token_set': True}
    mqtt_ok=all(mqtt.get(k)==v for k,v in exp_mqtt.items())
    exp_uart={'uart_baudrate':115200,'uart_data_bits':8,'uart_stop_bits':1,'uart_parity_mode':'none','uart_rx_gpio':18,'uart_tx_gpio':17}
    uart_ok=(uart_cfg==exp_uart)
    routes_ok=(dp['saved']=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
               and dp['effective']==dp['saved'] and dp['loopback'] is False and dp['mqtt_exclusive'] is False)
    match,reason=uart_matches_saved_active(uart_cfg,rt.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and match and rt.get('last_apply_error')=='')
    # Network parameters are intentionally not hard-coded here; record mode/static flag
    # and require the operator to compare static/SSID fields against the saved pre-run snapshot.
    net_cfg_ok=(net.get('net_mode')=='sta' and net.get('sta_use_static') is False)
    rec={'event':'final_verify','ts':now_iso(),'device_info':mask(info),
         'restore_uart_set':mask(restore_uart_set) if restore_uart_set else None,
         'loop_off':mask(loop_off) if loop_off else None,
         'route_set':mask(route_set) if route_set else None,
         'mqtt_config':mask(mqtt),'mqtt_ok':mqtt_ok,
         'uart_config':uart_cfg,'uart_ok':uart_ok,
         'datapipe':dp,'routes_ok':routes_ok,
         'uart_runtime':mask(rt),'runtime_ok':rt_ok,'active_match_reason':reason,
         'network_config_selected_ok':net_cfg_ok,
         'network_config_selected':{k:net.get(k) for k in ('net_mode','sta_use_static','sta_connected','sta_has_ip','cfg_state')},
         'device_mqtt':st.get('data',{}).get('mqtt'),
         'device_network':{k:st.get('data',{}).get('network',{}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected','sta_ssid')},
         'partition':st.get('data',{}).get('partition'),
         'uptime_ms':st.get('data',{}).get('uptime_ms'),
         'reset_reason':st.get('data',{}).get('reset_reason'),
         'overall_restore_ok':bool(mqtt_ok and uart_ok and routes_ok and rt_ok and net_cfg_ok)}
    EVENT.add(**rec)
    # explicit loopback off (idempotent safety) only if needed after verify? verify already false
    print(json.dumps({'mqtt_ok':mqtt_ok,'uart_ok':uart_ok,'routes_ok':routes_ok,'runtime_ok':rt_ok,'net_cfg_ok':net_cfg_ok,'overall_restore_ok':rec['overall_restore_ok'],'restore_uart_set':bool(restore_uart_set),'route_set':bool(route_set),'datapipe':dp,'network':rec['device_network']}, ensure_ascii=False, indent=1))
    await c.close()
asyncio.run(main())
