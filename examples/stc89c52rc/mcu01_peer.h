#ifndef MCU01_PEER_H
#define MCU01_PEER_H
/* Portable 8-bit C. Feed bytes in order from the main loop. The board owns
 * UART configuration, the inter-byte timeout and the blocking byte sender. */
void mcu01_putchar(unsigned char value);
void mcu01_reset(void);
void mcu01_feed(unsigned char value);
#endif
