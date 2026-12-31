/* MCU-01 reference peer. No GPIO or Flash side effects. 9600 8N1. */
#include "mcu01_peer.h"
typedef unsigned char octet;
static octet packet[40];
static octet used;

static octet checksum(octet count)
{
    octet i, j, crc = 0;
    for (i = 2; i < count; ++i) {
        crc ^= packet[i];
        for (j = 8; j; --j) {
            if (crc & 128) crc = (octet)((crc << 1) ^ 7);
            else crc <<= 1;
        }
    }
    return crc;
}

/* op 1 echoes bytes, op 2 returns protocol major/minor. Unknown op is NAK. */
static void respond(void)
{
    octet i, n = packet[5], status = 0;
    if (packet[4] == 1) {
        for (i = n; i; --i) packet[6 + i] = packet[5 + i];
    } else if (packet[4] == 2 && !n) {
        packet[7] = 1;
        packet[8] = 0;
        n = 2;
    } else {
        status = 1;
        n = 0;
    }
    packet[0] = 0x5A;
    packet[1] = 0xA5;
    packet[5] = n + 1;
    packet[6] = status;
    packet[7 + n] = checksum(7 + n);
    for (i = 0; i < 8 + n; ++i) mcu01_putchar(packet[i]);
}

void mcu01_reset(void) { used = 0; }

void mcu01_feed(octet value)
{
    if (!used && value != 0xA5) return;
    if (used == 1 && value != 0x5A) {
        used = (value == 0xA5);
        return;
    }
    packet[used++] = value;
    if (used < 6) return;
    if (packet[5] > 32) {
        mcu01_reset();
        return;
    }
    if (used == 7 + packet[5]) {
        if (value == checksum(used - 1)) respond();
        mcu01_reset();
    }
}
