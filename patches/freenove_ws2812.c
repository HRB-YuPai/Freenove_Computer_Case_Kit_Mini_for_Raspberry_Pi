#include "freenove_ws2812.h"

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "pico/stdlib.h"
#include "hardware/pio.h"
#include "ws2812.pio.h"

#define DEFAULT_NUM_LEDS 256
#define IS_RGBW false
#define MAX_WS2812_INSTANCES 4

/*
 * Force TLS allocation for this shared library when loaded via Python ctypes.
 * Without this, some glibc/Python combinations segfault on first TLS access
 * inside libpio (__thread PIO __pio).
 */
static __thread char freenove_ws2812_tls_anchor;

struct ws2812_instance {
    PIO pio;
    int sm;
    uint offset;
    uint gpio;
    int num_leds;
    uint32_t *led_show_buffer;
    uint32_t *led_original_buffer;
    uint32_t *led_wire_buffer;
    int is_initialized;
    uint led_brightness;
};

static ws2812_instance_t ws2812_instances[MAX_WS2812_INSTANCES];
static int instances_initialized = 0;
static PIO shared_pio = NULL;
static uint shared_program_offset = PIO_ORIGIN_INVALID;
static int shared_program_refcount = 0;

static void free_buffers(ws2812_instance_t *instance) {
    free(instance->led_original_buffer);
    free(instance->led_show_buffer);
    free(instance->led_wire_buffer);
    instance->led_original_buffer = NULL;
    instance->led_show_buffer = NULL;
    instance->led_wire_buffer = NULL;
}

static uint try_add_program(PIO pio) {
    pio_clear_error(pio);
    pio_enable_fatal_errors(pio, false);
    uint offset = pio_add_program(pio, &ws2812_program);
    if (pio_get_error(pio) || offset == PIO_ORIGIN_INVALID) {
        pio_clear_error(pio);
        offset = PIO_ORIGIN_INVALID;
    }
    pio_enable_fatal_errors(pio, true);
    return offset;
}

static uint ensure_program(PIO pio) {
    if (shared_pio == pio && shared_program_offset != PIO_ORIGIN_INVALID && shared_program_refcount > 0) {
        shared_program_refcount++;
        return shared_program_offset;
    }

    uint offset = try_add_program(pio);
    if (offset == PIO_ORIGIN_INVALID) {
        pio_enable_fatal_errors(pio, false);
        pio_clear_instruction_memory(pio);
        pio_clear_error(pio);
        pio_enable_fatal_errors(pio, true);
        shared_pio = NULL;
        shared_program_offset = PIO_ORIGIN_INVALID;
        shared_program_refcount = 0;
        offset = try_add_program(pio);
        if (offset == PIO_ORIGIN_INVALID) {
            fprintf(stderr, "freenove_ws2812: pio_add_program failed\n");
            return PIO_ORIGIN_INVALID;
        }
    }

    shared_pio = pio;
    shared_program_offset = offset;
    shared_program_refcount = 1;
    return offset;
}

static void release_program(PIO pio, uint offset) {
    if (shared_pio != pio || shared_program_offset != offset) {
        return;
    }
    if (shared_program_refcount > 0) {
        shared_program_refcount--;
    }
    if (shared_program_refcount == 0 && shared_program_offset != PIO_ORIGIN_INVALID) {
        pio_enable_fatal_errors(pio, false);
        pio_remove_program(pio, &ws2812_program, shared_program_offset);
        pio_clear_error(pio);
        pio_enable_fatal_errors(pio, true);
        shared_program_offset = PIO_ORIGIN_INVALID;
        shared_pio = NULL;
    }
}

ws2812_instance_t *freenove_ws2812_begin(int gpio_pin, int leds) {
    /* Touch TLS before any piolib call */
    freenove_ws2812_tls_anchor = 1;

    if (!instances_initialized) {
        memset(ws2812_instances, 0, sizeof(ws2812_instances));
        instances_initialized = 1;
    }

    ws2812_instance_t *instance = NULL;
    for (int i = 0; i < MAX_WS2812_INSTANCES; i++) {
        if (!ws2812_instances[i].is_initialized) {
            instance = &ws2812_instances[i];
            break;
        }
    }
    if (!instance) {
        fprintf(stderr, "freenove_ws2812: no free instance slot\n");
        return NULL;
    }

    memset(instance, 0, sizeof(*instance));
    instance->sm = -1;
    instance->num_leds = (leds <= 0) ? DEFAULT_NUM_LEDS : leds;

    instance->led_original_buffer = (uint32_t *)calloc((size_t)instance->num_leds, sizeof(uint32_t));
    instance->led_show_buffer = (uint32_t *)calloc((size_t)instance->num_leds, sizeof(uint32_t));
    instance->led_wire_buffer = (uint32_t *)calloc((size_t)instance->num_leds, sizeof(uint32_t));
    if (!instance->led_original_buffer || !instance->led_show_buffer || !instance->led_wire_buffer) {
        fprintf(stderr, "freenove_ws2812: malloc failed\n");
        free_buffers(instance);
        return NULL;
    }

    stdio_init_all();
    instance->pio = pio0;
    if (!instance->pio || PIO_IS_ERR(instance->pio)) {
        fprintf(stderr, "freenove_ws2812: failed to open PIO (err=%d)\n",
                instance->pio ? PIO_ERR_VAL(instance->pio) : -1);
        free_buffers(instance);
        return NULL;
    }
    pio_select(instance->pio);

    instance->sm = pio_claim_unused_sm(instance->pio, false);
    if (instance->sm < 0) {
        fprintf(stderr, "freenove_ws2812: no free state machine\n");
        free_buffers(instance);
        return NULL;
    }

    /*
     * Match raspberrypi/utils piotest.c:
     * claim SM -> config DMA xfer -> add program -> init.
     */
    if (pio_sm_config_xfer(instance->pio, (uint)instance->sm, PIO_DIR_TO_SM, 256, 1) != 0) {
        fprintf(stderr, "freenove_ws2812: pio_sm_config_xfer failed\n");
        pio_sm_unclaim(instance->pio, (uint)instance->sm);
        free_buffers(instance);
        return NULL;
    }

    instance->offset = ensure_program(instance->pio);
    if (instance->offset == PIO_ORIGIN_INVALID) {
        pio_sm_unclaim(instance->pio, (uint)instance->sm);
        free_buffers(instance);
        return NULL;
    }

    pio_sm_clear_fifos(instance->pio, (uint)instance->sm);
    pio_sm_set_clkdiv(instance->pio, (uint)instance->sm, 1.0f);
    pio_select(instance->pio);
    ws2812_program_init(instance->pio, (uint)instance->sm, instance->offset,
                        (uint)gpio_pin, 800000.0f, IS_RGBW);

    instance->gpio = (uint)gpio_pin;
    instance->led_brightness = 255;
    instance->is_initialized = 1;
    return instance;
}

void freenove_ws2812_stop(ws2812_instance_t *instance) {
    if (!instance || !instance->is_initialized) {
        return;
    }

    if (instance->led_show_buffer && instance->led_wire_buffer) {
        memset(instance->led_original_buffer, 0, (size_t)instance->num_leds * sizeof(uint32_t));
        memset(instance->led_show_buffer, 0, (size_t)instance->num_leds * sizeof(uint32_t));
        freenove_ws2812_show(instance);
        usleep((useconds_t)instance->num_leds * 50u);
    }

    if (instance->pio && instance->sm >= 0) {
        pio_sm_set_enabled(instance->pio, (uint)instance->sm, false);
        pio_sm_unclaim(instance->pio, (uint)instance->sm);
    }

    if (instance->pio) {
        release_program(instance->pio, instance->offset);
    }

    free_buffers(instance);
    instance->is_initialized = 0;
    instance->pio = NULL;
    instance->sm = -1;
    instance->offset = 0;
}

void freenove_ws2812_set_brightness(ws2812_instance_t *instance, uint8_t brightness) {
    if (!instance || !instance->is_initialized) {
        return;
    }

    instance->led_brightness = brightness;
    for (int i = 0; i < instance->num_leds; i++) {
        uint8_t d1 = (instance->led_original_buffer[i] >> 16) & 0xff;
        uint8_t d2 = (instance->led_original_buffer[i] >> 8) & 0xff;
        uint8_t d3 = instance->led_original_buffer[i] & 0xff;
        d1 = (uint8_t)((d1 * instance->led_brightness) / 255);
        d2 = (uint8_t)((d2 * instance->led_brightness) / 255);
        d3 = (uint8_t)((d3 * instance->led_brightness) / 255);
        instance->led_show_buffer[i] =
            ((uint32_t)d1 << 16) | ((uint32_t)d2 << 8) | (uint32_t)d3;
    }
}

void freenove_ws2812_set_pixel_color(ws2812_instance_t *instance, unsigned int index,
                                     uint8_t r, uint8_t g, uint8_t b) {
    if (!instance || !instance->is_initialized) {
        return;
    }
    if (index >= (unsigned int)instance->num_leds) {
        return;
    }

    uint8_t red = (uint8_t)((r * instance->led_brightness) / 255);
    uint8_t green = (uint8_t)((g * instance->led_brightness) / 255);
    uint8_t blue = (uint8_t)((b * instance->led_brightness) / 255);
    instance->led_original_buffer[index] =
        ((uint32_t)r << 16) | ((uint32_t)g << 8) | (uint32_t)b;
    instance->led_show_buffer[index] =
        ((uint32_t)red << 16) | ((uint32_t)green << 8) | (uint32_t)blue;
}

int freenove_ws2812_num_pixels(ws2812_instance_t *instance) {
    if (!instance || !instance->is_initialized) {
        return 0;
    }
    return instance->num_leds;
}

void freenove_ws2812_show(ws2812_instance_t *instance) {
    if (!instance || !instance->is_initialized || !instance->pio || instance->sm < 0) {
        return;
    }

    for (int i = 0; i < instance->num_leds; i++) {
        instance->led_wire_buffer[i] = instance->led_show_buffer[i] << 8u;
    }

    pio_select(instance->pio);
    if (pio_sm_xfer_data(instance->pio, (uint)instance->sm, PIO_DIR_TO_SM,
                         (uint)instance->num_leds * (uint)sizeof(uint32_t),
                         instance->led_wire_buffer) != 0) {
        fprintf(stderr, "freenove_ws2812: pio_sm_xfer_data failed\n");
    }
}

uint32_t freenove_ws2812_wheel(uint8_t wheel_pos) {
    uint8_t r, g, b;
    wheel_pos = (uint8_t)(255 - wheel_pos);

    if (wheel_pos < 85) {
        r = (uint8_t)(255 - (wheel_pos * 3));
        g = 0;
        b = (uint8_t)(wheel_pos * 3);
    } else if (wheel_pos < 170) {
        wheel_pos = (uint8_t)(wheel_pos - 85);
        r = 0;
        g = (uint8_t)(wheel_pos * 3);
        b = (uint8_t)(255 - (wheel_pos * 3));
    } else {
        wheel_pos = (uint8_t)(wheel_pos - 170);
        r = (uint8_t)(wheel_pos * 3);
        g = (uint8_t)(255 - (wheel_pos * 3));
        b = 0;
    }
    return ((uint32_t)r << 16) | ((uint32_t)g << 8) | (uint32_t)b;
}

/* Compatibility wrappers */
ws2812_instance_t *begin(int gpio_pin, int leds) {
    return freenove_ws2812_begin(gpio_pin, leds);
}
void stop(ws2812_instance_t *instance) { freenove_ws2812_stop(instance); }
void setBrightness(ws2812_instance_t *instance, uint8_t brightness) {
    freenove_ws2812_set_brightness(instance, brightness);
}
void setPixelColor(ws2812_instance_t *instance, unsigned int index, uint8_t r, uint8_t g, uint8_t b) {
    freenove_ws2812_set_pixel_color(instance, index, r, g, b);
}
int numPixels(ws2812_instance_t *instance) { return freenove_ws2812_num_pixels(instance); }
void show(ws2812_instance_t *instance) { freenove_ws2812_show(instance); }
uint32_t wheel(uint8_t wheel_pos) { return freenove_ws2812_wheel(wheel_pos); }
