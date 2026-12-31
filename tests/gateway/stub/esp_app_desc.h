#pragma once
#include <stdint.h>
#define ESP_APP_DESC_MAGIC_WORD 0xabcd5432u
typedef struct {
    uint32_t magic_word, reserved[3];
    char version[32], project_name[32];
    uint8_t before_hash[64], app_elf_sha256[32], unused[80];
} esp_app_desc_t;
const esp_app_desc_t *esp_app_get_description(void);
