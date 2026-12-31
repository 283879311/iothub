#pragma once
#include "esp_err.h"
#include <stdint.h>
#define ESP_IMAGE_HEADER_MAGIC 0xe9
#define CONFIG_IDF_FIRMWARE_CHIP_ID 0
typedef struct {
    uint8_t magic, segment_count, pad[10];
    uint16_t chip_id;
    uint8_t tail[10];
} esp_image_header_t;
typedef struct { uint32_t load_addr, data_len; } esp_image_segment_header_t;
typedef struct { uint32_t offset, size; } esp_partition_pos_t;
typedef struct { uint32_t image_len; } esp_image_metadata_t;
esp_err_t esp_image_get_metadata(const esp_partition_pos_t *, esp_image_metadata_t *);
