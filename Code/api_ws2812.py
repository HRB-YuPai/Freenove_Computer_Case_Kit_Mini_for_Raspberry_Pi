import ctypes
import os
import time

LIB_PATH = "/usr/local/lib/libfreenove_ws2812_lib.so"
PIO_LIB_CANDIDATES = (
    "/usr/local/lib/libpio.so",
    "/usr/local/lib/libpio.so.0",
    "/usr/lib/libpio.so",
    "/usr/lib/aarch64-linux-gnu/libpio.so",
)


def _load_library():
    # Preload libpio so TLS is ready before freenove calls into piolib.
    for pio_path in PIO_LIB_CANDIDATES:
        if os.path.exists(pio_path):
            try:
                ctypes.CDLL(pio_path, mode=ctypes.RTLD_GLOBAL)
                break
            except OSError:
                pass

    if not os.path.exists(LIB_PATH):
        raise FileNotFoundError(f"Library not found at {LIB_PATH}")

    mode = getattr(ctypes, "RTLD_GLOBAL", 0) | getattr(ctypes, "RTLD_NOW", 2)
    lib = ctypes.CDLL(LIB_PATH, mode=mode)

    # Unique symbol names (avoid generic begin/show/stop).
    lib.freenove_ws2812_begin.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.freenove_ws2812_begin.restype = ctypes.c_void_p

    lib.freenove_ws2812_set_pixel_color.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint8,
    ]
    lib.freenove_ws2812_set_pixel_color.restype = None

    lib.freenove_ws2812_show.argtypes = [ctypes.c_void_p]
    lib.freenove_ws2812_show.restype = None

    lib.freenove_ws2812_stop.argtypes = [ctypes.c_void_p]
    lib.freenove_ws2812_stop.restype = None

    lib.freenove_ws2812_set_brightness.argtypes = [ctypes.c_void_p, ctypes.c_uint8]
    lib.freenove_ws2812_set_brightness.restype = None

    lib.freenove_ws2812_num_pixels.argtypes = [ctypes.c_void_p]
    lib.freenove_ws2812_num_pixels.restype = ctypes.c_int

    lib.freenove_ws2812_wheel.argtypes = [ctypes.c_uint8]
    lib.freenove_ws2812_wheel.restype = ctypes.c_uint32

    return lib


lib = _load_library()


class WS2812:
    def __init__(self, led_count=6, led_pin=26, led_brightness=255, order="GRB"):
        self.instance = lib.freenove_ws2812_begin(int(led_pin), int(led_count))
        if not self.instance:
            raise RuntimeError("Failed to initialize WS2812")

        self.led_count = led_count
        self.led_pin = led_pin
        self.led_brightness = led_brightness
        self.led_order = order
        self._closed = False

        self.setBrightness(led_brightness)
        self.setAllPixelColor((0, 0, 0))

    def __del__(self):
        try:
            self.deinit()
        except Exception:
            pass

    def getLedType(self):
        return self.led_order

    def setLedType(self, order):
        self.led_order = order

    def setBrightness(self, brightness):
        if self._closed or not self.instance:
            return
        self.led_brightness = brightness
        lib.freenove_ws2812_set_brightness(self.instance, brightness)

    def getBrightness(self):
        return self.led_brightness

    def setPixelColor(self, index, color):
        if self._closed or not self.instance:
            return
        r, g, b = color
        if self.led_order == "GRB":
            lib.freenove_ws2812_set_pixel_color(self.instance, index, g, r, b)
        elif self.led_order == "RGB":
            lib.freenove_ws2812_set_pixel_color(self.instance, index, r, g, b)
        elif self.led_order == "BRG":
            lib.freenove_ws2812_set_pixel_color(self.instance, index, b, r, g)
        elif self.led_order == "RBG":
            lib.freenove_ws2812_set_pixel_color(self.instance, index, r, b, g)
        elif self.led_order == "GBR":
            lib.freenove_ws2812_set_pixel_color(self.instance, index, g, b, r)
        elif self.led_order == "BGR":
            lib.freenove_ws2812_set_pixel_color(self.instance, index, b, g, r)
        else:
            lib.freenove_ws2812_set_pixel_color(self.instance, index, g, r, b)

    def setAllPixelColor(self, color):
        for i in range(self.led_count):
            self.setPixelColor(i, color)

    def show(self):
        if self._closed or not self.instance:
            return
        lib.freenove_ws2812_show(self.instance)
        time.sleep(0.0001)

    def clear(self):
        self.setAllPixelColor((0, 0, 0))
        self.show()
        time.sleep(0.0001)

    def numPixels(self):
        return self.led_count

    def wheel(self, pos):
        pos = pos & 0xFF
        wheel_pos = 255 - pos
        if wheel_pos < 85:
            r = 255 - (wheel_pos * 3)
            g = 0
            b = wheel_pos * 3
        elif wheel_pos < 170:
            wheel_pos -= 85
            r = 0
            g = wheel_pos * 3
            b = 255 - (wheel_pos * 3)
        else:
            wheel_pos -= 170
            r = wheel_pos * 3
            g = 255 - (wheel_pos * 3)
            b = 0
        return (r, g, b)

    def deinit(self):
        if getattr(self, "_closed", False):
            return
        if hasattr(self, "instance") and self.instance:
            try:
                lib.freenove_ws2812_stop(self.instance)
            finally:
                self.instance = None
                self._closed = True


if __name__ == "__main__":
    import sys

    strip = None
    try:
        strip = WS2812()
        print("WS2812 initialization successful")
        print("Press Ctrl+C to exit program")

        strip.setBrightness(100)

        strip.setAllPixelColor((255, 0, 0))
        strip.show()
        time.sleep(1)

        strip.setAllPixelColor((0, 255, 0))
        strip.show()
        time.sleep(1)

        strip.setAllPixelColor((0, 0, 255))
        strip.show()
        time.sleep(1)

        for i in range(255):
            strip.setBrightness(i)
            strip.show()
            time.sleep(0.01)
        for i in range(255, 0, -1):
            strip.setBrightness(i)
            strip.show()
            time.sleep(0.01)

        strip.setBrightness(50)
        for i in range(255):
            for j in range(strip.numPixels()):
                color = strip.wheel((j * 256 // strip.numPixels()) + i)
                strip.setPixelColor(j, color)
            strip.show()
            time.sleep(0.01)

    except Exception as e:
        print(f"Error occurred: {e}")
    finally:
        if strip is not None:
            strip.clear()
            strip.deinit()
        sys.exit(1)
