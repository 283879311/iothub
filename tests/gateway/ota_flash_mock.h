#pragma once
#include "esp_ota_ops.h"
#include "esp_image_format.h"

_Static_assert(sizeof(esp_image_header_t)==24 && sizeof(esp_app_desc_t)==256, "ESP32 layout");
static esp_app_desc_t simulated_running = {.version="1.3.0"};
const esp_app_desc_t *esp_app_get_description(void) { return &simulated_running; }

static const esp_partition_t slots[] = {{0,16,0x10000,0x1e0000},{0,17,0x1f0000,0x1e0000}};
static uint8_t flash_bytes[0x1e0000];
static unsigned boot, running, writes, begins, aborts, ends, selects;
static size_t used;
static bool opened;
static enum {OKAY, WRONG_SLOT, PENDING, BEGIN_FAIL, WRITE_FAIL, END_FAIL, BAD_LEN,
             BAD_DESC, CORRUPT, READ_FAIL, SELECT_FAIL, STOP_IN_WRITE} fault;

const esp_partition_t *esp_ota_get_running_partition(void) {return slots+running;}
const esp_partition_t *esp_ota_get_boot_partition(void) {return slots+boot;}
const esp_partition_t *esp_ota_get_next_update_partition(const esp_partition_t *from)
{
    assert(!from);
    return slots+(fault==WRONG_SLOT ? running : 1-running);
}
esp_err_t esp_ota_get_state_partition(const esp_partition_t *p, esp_ota_img_states_t *state)
{
    assert(p==slots+running);
    *state = fault==PENDING ? ESP_OTA_IMG_PENDING_VERIFY : ESP_OTA_IMG_VALID;
    return ESP_OK;
}
static unsigned confirm_calls, rollback_calls;
static bool fail_confirm;
esp_err_t esp_ota_mark_app_valid_cancel_rollback(void)
{
    assert(fault == PENDING);
    ++confirm_calls;
    if (fail_confirm) return ESP_FAIL;
    fault = OKAY;
    return ESP_OK;
}
esp_err_t esp_ota_mark_app_invalid_rollback_and_reboot(void)
{
    ++rollback_calls;
    return ESP_FAIL; /* a real successful rollback does not return */
}
esp_err_t esp_ota_begin(const esp_partition_t *p, size_t size, esp_ota_handle_t *handle)
{
    assert(!opened && p==slots+1-running && size==OTA_WITH_SEQUENTIAL_WRITES);
    if (fault==BEGIN_FAIL) return ESP_FAIL;
    *handle=++begins;
    opened=true;
    used=0;
    return ESP_OK;
}
esp_err_t esp_ota_write(esp_ota_handle_t h, const void *data, size_t len)
{
    assert(opened && h==begins && used+len<=sizeof(flash_bytes));
    if (fault==WRITE_FAIL) return ESP_FAIL;
    if (fault==STOP_IN_WRITE) {
        ota_dl_disconnect();
        assert(opened);
    }
    ++writes;
    memcpy(flash_bytes+used,data,len);
    used+=len;
    return ESP_OK;
}
esp_err_t esp_ota_abort(esp_ota_handle_t h)
{
    assert(opened && h==begins);
    opened=false;
    ++aborts;
    return ESP_OK;
}
esp_err_t esp_ota_end(esp_ota_handle_t h)
{
    assert(opened && h==begins);
    opened=false;
    ++ends;
    if (fault==CORRUPT) flash_bytes[used-1]^=1;
    return fault==END_FAIL ? ESP_FAIL : ESP_OK;
}
esp_err_t esp_image_get_metadata(const esp_partition_pos_t *p, esp_image_metadata_t *m)
{
    assert(!opened && p->offset==slots[1-running].address);
    m->image_len=used-(fault==BAD_LEN);
    return ESP_OK;
}
esp_err_t esp_ota_get_partition_description(const esp_partition_t *p, esp_app_desc_t *d)
{
    assert(!opened && p==slots+1-running);
    memcpy(d,flash_bytes+32,sizeof(*d));
    if (fault==BAD_DESC) d->project_name[0]='X';
    return ESP_OK;
}
esp_err_t esp_partition_read(const esp_partition_t *p, size_t off, void *dst, size_t n)
{
    assert(!opened && p==slots+1-running && off+n<=used);
    if (fault==READ_FAIL) return ESP_FAIL;
    memcpy(dst,flash_bytes+off,n);
    return ESP_OK;
}
esp_err_t esp_ota_set_boot_partition(const esp_partition_t *p)
{
    assert(!opened && p==slots+1-running && boot==running);
    ++selects;
    if (fault==SELECT_FAIL) return ESP_FAIL;
    boot=1-running;
    return ESP_OK;
}
