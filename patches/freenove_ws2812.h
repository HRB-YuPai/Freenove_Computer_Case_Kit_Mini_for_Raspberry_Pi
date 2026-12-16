#ifndef FREENOVE_WS2812_H
#define FREENOVE_WS2812_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdint.h>

typedef struct ws2812_instance ws2812_instance_t;

/* Prefer these names from Python/ctypes (avoid generic begin/show/stop). */
ws2812_instance_t *freenove_ws2812_begin(int gpio_pin, int leds);
void freenove_ws2812_stop(ws2812_instance_t *instance);
void freenove_ws2812_set_brightness(ws2812_instance_t *instance, uint8_t brightness);
void freenove_ws2812_set_pixel_color(ws2812_instance_t *instance, unsigned int index,
                                     uint8_t r, uint8_t g, uint8_t b);
int freenove_ws2812_num_pixels(ws2812_instance_t *instance);
void freenove_ws2812_show(ws2812_instance_t *instance);
uint32_t freenove_ws2812_wheel(uint8_t wheel_pos);

/* Compatibility aliases */
ws2812_instance_t *begin(int gpio_pin, int leds);
void stop(ws2812_instance_t *instance);
void setBrightness(ws2812_instance_t *instance, uint8_t brightness);
void setPixelColor(ws2812_instance_t *instance, unsigned int index, uint8_t r, uint8_t g, uint8_t b);
int numPixels(ws2812_instance_t *instance);
void show(ws2812_instance_t *instance);
uint32_t wheel(uint8_t wheel_pos);

#ifdef __cplusplus
}
#endif

#endif
