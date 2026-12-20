#pragma once
/* Consume the mbuf on every custom notify result, as NimBLE does. Failures
 * operate on the selected call, independently of byte content. */
#define BLE_HS_ENOMEM 6
#define BLE_HS_ENOTCONN 7
#define BLE_HS_EINVAL 3
#define OS_ENOMEM 1
#define BLE_HS_CONN_HANDLE_NONE UINT16_MAX
#define CONFIG_BT_NIMBLE_MSYS_1_BLOCK_COUNT 32
#define CONFIG_BT_NIMBLE_MSYS_2_BLOCK_COUNT 24
static _Atomic bool s_connected = true, s_data_subscribed = true;
static bool s_cmd_subscribed = true, s_cmd_rx_unsub_warned, charge_mbufs;
static _Atomic uint16_t s_conn_handle = 9, s_mtu = 23;
static uint16_t s_tx_val_handle = 1, s_cmd_tx_val_handle = 2;
static uint32_t s_last_tx_ms;
static int notify_budget = -1;
static unsigned notify_calls, fail_notify, fail_alloc, fail_append, alloc_calls, mbufs_live;
static int free_mbufs = 56;
static size_t cmd_sent;
static void (*before_submit)(void);
struct os_mbuf { size_t len; uint8_t bytes[512]; };
esp_err_t app_ble_gatts_start(void) { return ESP_OK; }
static inline int os_msys_num_free(void) { return free_mbufs; }
static inline int os_msys_count(void) { return 56; }
static struct os_mbuf *os_msys_get_pkthdr(uint16_t len, uint16_t hdr)
{
    assert(!hdr && len && len <= 512);
    if (++alloc_calls == fail_alloc || !free_mbufs) return NULL;
    mbufs_live++;
    return calloc(1, sizeof(struct os_mbuf));
}
static void os_mbuf_free_chain(struct os_mbuf *om)
{
    assert(om && mbufs_live);
    mbufs_live--;
    free(om);
}
static int os_mbuf_append(struct os_mbuf *om, const uint8_t *data, uint16_t n)
{
    if (alloc_calls == fail_append) return OS_ENOMEM;
    memcpy(om->bytes, data, n);
    om->len = n;
    if (before_submit) before_submit();
    return 0;
}
static int ble_gatts_notify_custom(uint16_t conn, uint16_t handle, struct os_mbuf *om)
{
    assert(conn == s_conn_handle && om->len <= (size_t)s_mtu - 3);
    int rc = 0;
    if (handle == s_cmd_tx_val_handle) {
        cmd_sent += om->len;
    } else {
        assert(handle == s_tx_val_handle);
        if (++notify_calls == fail_notify) rc = BLE_HS_ENOMEM;
        else if (!notify_budget) rc = BLE_HS_ENOTCONN;
        else {
            if (notify_budget > 0) notify_budget--;
            if (charge_mbufs) free_mbufs -= 2;
            capture(BLE, om->bytes, om->len);
        }
    }
    os_mbuf_free_chain(om);
    return rc;
}
