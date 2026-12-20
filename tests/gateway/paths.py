"""Build the actual transport functions against simulated SDK calls."""
from pathlib import Path

main = Path("../../main")
mqtt = (main / "mqtt.c").read_text()
ble = (main / "bt_gatts_nimble.c").read_text()


def emit(source, start, end):
    assert source.count(start) == 1, start
    body = source[source.index(start):]
    print(body[:body.index(end)])


emit(ble, "#define NUS_NOTIFY_CHUNK_CAP", "\n")
emit(ble, "void app_ble_gatts_nimble_on_subscribe(", "void app_ble_gatts_nimble_on_mtu(")
emit(ble, "static bool ble_data_should_yield(", "bool app_ble_gatts_connected(")
emit(mqtt, "static char s_data_up_topic", "static void app_mqtt_build_data_topics")
emit(mqtt, "static bool app_mqtt_dp_try_online(", "static void app_mqtt_dp_flush_task(")
emit(mqtt, "static void app_mqtt_apply_shared_attrs(", "static void app_mqtt_republish_boost_task(")
emit(mqtt, "static app_mqtt_rx_t s_rx;", "static void app_mqtt_event_handler(")
for event in ("CONNECTED", "DISCONNECTED"):
    block = mqtt.split("case MQTT_EVENT_" + event + ": {", 1)[1].split("break;", 1)[0]
    assert "app_mqtt_rx_reset(&s_rx);" in block
