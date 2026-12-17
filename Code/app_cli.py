#!/usr/bin/env python3
# app_cli.py
"""Headless command line control for the Freenove Computer Case Kit Mini (FNK0108 / FNK0113).

Everything the GUI (app_ui.py) can do, without a desktop:
  * show system monitor data (CPU / RAM / disk / temperature / fan PWM)
  * configure the LED strip, fan and OLED (same app_config.json the GUI uses)
  * start / stop / restart the background systemd services (task_led / task_fan / task_oled)

Like the GUI, settings are stored in app_config.json and take effect through the
background services. When a service is already installed, changing its settings
restarts it automatically so the new settings apply at once (use --no-apply to skip).

Examples:
  python3 app_cli.py status
  python3 app_cli.py monitor --watch
  python3 app_cli.py led --mode rainbow
  python3 app_cli.py led --mode static --color 255 0 0 --brightness 128
  python3 app_cli.py led start
  python3 app_cli.py fan --mode temp --low-temp 45 --high-temp 75 --hyst 3 --low-duty 60 --high-duty 220
  python3 app_cli.py fan --mode manual --duty 180
  python3 app_cli.py fan start
  python3 app_cli.py oled --disable 1 --time 2 5 --usage-order mem,cpu,disk
  python3 app_cli.py start all
  python3 app_cli.py stop led
"""

import argparse
import json
import os
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# ConfigManager and ServiceGenerator both work relative to the current directory,
# exactly as they do for app_ui.py and the systemd services.
os.chdir(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from api_json import ConfigManager  # noqa: E402

CONFIG_FILE = 'app_config.json'

KIT_NAMES = {
    1: "FNK0108: Freenove Computer Case Kit Mini for Raspberry Pi",
    2: "FNK0113: Freenove Tower Cooler for Raspberry Pi",
}

# Same order/indexes as the GUI radio buttons and task_led.py
LED_MODES = ["rainbow", "gradual", "breathing", "blink", "rotate", "following", "static", "code", "close"]
LED_MODES_USING_COLOR = {"breathing", "blink", "rotate", "following", "static"}

# Same order/indexes as the GUI radio buttons and task_fan.py
FAN_MODES = ["temp", "manual", "default"]
FAN_MODE_DESC = {
    "temp": "temperature curve controlled by this program",
    "manual": "fixed duty cycle",
    "default": "Raspberry Pi firmware default fan control",
}

# Limits copied from app_ui_fan.py
FAN_LOW_TEMP_RANGE = (0, 50)
FAN_HIGH_TEMP_RANGE = (50, 100)
FAN_HYST_RANGE = (1, 5)
FAN_LOW_DUTY_RANGE = (0, 100)
FAN_HIGH_DUTY_RANGE = (101, 255)
FAN_MANUAL_DUTY_RANGE = (0, 255)

# Options copied from app_ui_oled.py
OLED_DATE_FORMATS = ["ymd", "mdy", "dmy"]
OLED_DATE_FORMAT_DESC = ["Year-Month-Day", "Month-Day-Year", "Day-Month-Year"]
OLED_TIME_FORMATS = ["24", "12"]
OLED_USAGE_ORDERS = ["cpu,mem,disk", "cpu,disk,mem", "mem,cpu,disk", "disk,cpu,mem", "mem,disk,cpu", "disk,mem,cpu"]
OLED_FAN_ORDERS = ["temp,duty", "duty,temp"]
OLED_SCREEN_DESC = {1: "date / time", 2: "IP + CPU/MEM/DISK usage", 3: "CPU temp + fan duty"}
OLED_MIN_DISPLAY_TIME = 0.5

SERVICES = {
    "led": ("task_led.py", "task_led.service"),
    "fan": ("task_fan.py", "task_fan.service"),
    "oled": ("task_oled.py", "task_oled.service"),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def fail(message):
    print(f"Error: {message}", file=sys.stderr)
    sys.exit(2)


def ensure_root():
    """Re-run this command with sudo, the same way run_app.sh starts the GUI."""
    if os.geteuid() == 0:
        return
    print("Root privileges are required, re-running with sudo...", file=sys.stderr)
    os.execvp("sudo", ["sudo", sys.executable, os.path.abspath(__file__)] + sys.argv[1:])


def check_range(name, value, value_range):
    low, high = value_range
    if not low <= value <= high:
        fail(f"{name} must be between {low} and {high} (got {value})")
    return value


def parse_choice(name, value, choices):
    """Accept either an index or a (case-insensitive) name."""
    text = str(value).strip().lower().replace(" ", "")
    if text in choices:
        return choices.index(text)
    if text.isdigit() and 0 <= int(text) < len(choices):
        return int(text)
    fail(f"invalid {name} '{value}', choose one of: " +
         ", ".join(f"{i}/{c}" for i, c in enumerate(choices)))


def load_config(interactive=True):
    config = ConfigManager(CONFIG_FILE, interactive=interactive and sys.stdin.isatty())
    if config.get_kit_type() is None:
        print("Note: kit type is not set, LED pin defaults to FNK0108. "
              "Set it with: app_cli.py kit 1|2", file=sys.stderr)
    return config


def systemctl_state(service_name, verb):
    try:
        result = subprocess.run(["systemctl", verb, service_name],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=10)
        return result.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def service_installed(target):
    return os.path.exists(os.path.join('/etc/systemd/system/', SERVICES[target][1]))


def service_generator(target):
    from api_service import ServiceGenerator
    filename, service_name = SERVICES[target]
    return ServiceGenerator(filename=filename, service_name=service_name)


def oled_detected():
    try:
        from api_systemInfo import SystemInformation
        return SystemInformation().scan_oled_i2c_address_is_exists()
    except Exception:
        return False


def report(label, result):
    if result is None:
        print(f"{label}: failed")
        return False
    results = result.values() if isinstance(result, dict) else [result]
    ok = all(getattr(r, 'returncode', 0) == 0 for r in results)
    if ok:
        print(f"{label}: ok")
    else:
        errors = "; ".join((getattr(r, 'stderr', '') or '').strip() for r in results
                           if getattr(r, 'returncode', 0) != 0)
        print(f"{label}: failed {errors}")
    return ok


# ---------------------------------------------------------------------------
# Service control (same behaviour as the Start Task / Stop Task buttons)
# ---------------------------------------------------------------------------

def service_start(target):
    generator = service_generator(target)
    if generator.check_service_is_exist():
        return report(f"{target}: restart {SERVICES[target][1]}", generator.restart_service_on_rpi())
    return report(f"{target}: create and start {SERVICES[target][1]}", generator.create_service_on_rpi())


def service_stop(target):
    generator = service_generator(target)
    if not generator.check_service_is_exist():
        print(f"{target}: {SERVICES[target][1]} is not installed, nothing to stop")
        return True
    service_name = SERVICES[target][1]
    # Stopping sends SIGTERM: the task turns the LEDs off / gives the fan back to
    # the firmware / clears the OLED before exiting.
    ok = report(f"{target}: stop {service_name}",
                generator.run_system_command(f"systemctl stop {service_name}"))
    # Disable before deleting the unit file, otherwise the boot symlink is left behind.
    report(f"{target}: disable {service_name}",
           generator.run_system_command(f"systemctl disable {service_name}"))
    generator.delete_my_service()
    generator.run_system_command("systemctl daemon-reload")
    print(f"{target}: removed {service_name}")
    return ok


def service_restart(target):
    generator = service_generator(target)
    if not generator.check_service_is_exist():
        print(f"{target}: {SERVICES[target][1]} is not installed, use 'start' first")
        return False
    return report(f"{target}: restart {SERVICES[target][1]}", generator.restart_service_on_rpi())


def apply_changes(target, no_apply):
    """Settings live in app_config.json, the running service picks them up on restart."""
    if no_apply:
        print(f"Saved. Run 'app_cli.py {target} restart' to apply.")
    elif service_installed(target):
        service_restart(target)
    else:
        print(f"Saved. The {target} background task is not running, start it with: app_cli.py {target} start")


def run_action(target, action):
    if action == "start":
        return service_start(target)
    if action == "stop":
        return service_stop(target)
    if action == "restart":
        return service_restart(target)
    return True


# ---------------------------------------------------------------------------
# Printing
# ---------------------------------------------------------------------------

def print_service_line(target):
    service_name = SERVICES[target][1]
    installed = service_installed(target)
    active = systemctl_state(service_name, "is-active") if installed else "-"
    enabled = systemctl_state(service_name, "is-enabled") if installed else "-"
    print(f"  service : {service_name}  installed={'yes' if installed else 'no'}  "
          f"active={active}  enabled={enabled}")


def print_led(config):
    led = config.get_section('LED')
    mode = led.get('mode', 0)
    mode_name = LED_MODES[mode] if 0 <= mode < len(LED_MODES) else f"unknown({mode})"
    print("LED")
    print(f"  mode       : {mode} ({mode_name})")
    color_note = "" if mode_name in LED_MODES_USING_COLOR else "  (not used by this mode)"
    print(f"  color      : R={led.get('red_value', 0)} G={led.get('green_value', 0)} "
          f"B={led.get('blue_value', 255)}{color_note}")
    print(f"  brightness : {led.get('brightness', 255)}")
    print_service_line("led")


def print_fan(config):
    fan = config.get_section('Fan')
    mode = fan.get('mode', 2)
    mode_name = FAN_MODES[mode] if 0 <= mode < len(FAN_MODES) else f"unknown({mode})"
    temp = fan.get('temp_mode_config', {})
    print("Fan")
    print(f"  mode        : {mode} ({mode_name}: {FAN_MODE_DESC.get(mode_name, '')})")
    print(f"  manual duty : {fan.get('manual_mode_duty', 255)} / 255")
    print(f"  temp mode   : low {temp.get('fan_temp_threshold_low', 45)}°C -> duty {temp.get('fan_temp_mode_duty_low', 50)}, "
          f"high {temp.get('fan_temp_threshold_high', 80)}°C -> duty {temp.get('fan_temp_mode_duty_high', 200)}, "
          f"hysteresis {temp.get('fan_temp_threshold_hyst', 3)}°C")
    print_service_line("fan")


def print_oled(config, detected=None):
    oled = config.get_section('OLED')
    s1, s2, s3 = (oled.get(f'screen{i}', {}) for i in (1, 2, 3))
    if detected is None:
        detected = oled_detected()
    print(f"OLED{'' if detected else '  (not detected on I2C bus 1)'}")
    for i, screen in ((1, s1), (2, s2), (3, s3)):
        print(f"  screen{i} [{OLED_SCREEN_DESC[i]}] : "
              f"{'on ' if screen.get('is_run_on_oled', True) else 'off'}  {screen.get('display_time', 3.0)}s")
    date_format = s1.get('data_format', 0)
    time_format = s1.get('time_format', 0)
    usage_order = s2.get('interchange', 0)
    fan_order = s3.get('interchange', 0)
    print(f"  date format : {OLED_DATE_FORMATS[date_format]} ({OLED_DATE_FORMAT_DESC[date_format]})")
    print(f"  time format : {OLED_TIME_FORMATS[time_format]}-hour")
    print(f"  usage order : {OLED_USAGE_ORDERS[usage_order]}")
    print(f"  fan order   : {OLED_FAN_ORDERS[fan_order]}")
    print_service_line("oled")


def read_monitor():
    from api_systemInfo import SystemInformation
    info = SystemInformation()
    memory = info.get_raspberry_pi_memory_usage()
    disk = info.get_raspberry_pi_disk_usage()
    duty = info.get_raspberry_pi_fan_duty()
    return {
        "cpu": info.get_raspberry_pi_cpu_usage(),
        "ram": memory[0] if isinstance(memory, list) else memory,
        "ram_gb": memory[1:3] if isinstance(memory, list) else None,
        "disk": disk[0] if isinstance(disk, list) else disk,
        "disk_gb": disk[1:3] if isinstance(disk, list) else None,
        "temp": info.get_raspberry_pi_cpu_temperature(),
        "fan_duty": duty,
        "fan_percent": (duty / 255 * 100) if duty >= 0 else None,
        "thermal_control": info.get_cpu_thermal_control(),
    }


def format_monitor(data, fahrenheit=False):
    temp = data["temp"] * 9 / 5 + 32 if fahrenheit else data["temp"]
    unit = "°F" if fahrenheit else "°C"
    fan = (f"{data['fan_percent']:.1f}% ({data['fan_duty']}/255)"
           if data["fan_percent"] is not None else "n/a")
    return (f"CPU {data['cpu']:5.1f}%  RAM {data['ram']:5.1f}%  Disk {data['disk']:5.1f}%  "
            f"Temp {temp:5.1f}{unit}  Fan {fan}")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_status(args):
    config = load_config()
    kit = config.get_kit_type()
    print(f"Kit : {KIT_NAMES.get(kit, 'not set')}")
    try:
        print(f"Now : {format_monitor(read_monitor(), args.fahrenheit)}")
    except Exception as e:
        print(f"Now : monitor data unavailable ({e})")
    print()
    print_led(config)
    print()
    print_fan(config)
    print()
    print_oled(config)


def cmd_monitor(args):
    if args.json:
        print(json.dumps(read_monitor()))
        return
    if not args.watch:
        print(format_monitor(read_monitor(), args.fahrenheit))
        return
    try:
        while True:
            print(f"{time.strftime('%H:%M:%S')}  {format_monitor(read_monitor(), args.fahrenheit)}", flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print()


def cmd_config(args):
    config = load_config()
    print(json.dumps(config.get_all_config(), indent=2, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Dashboard: full-screen terminal monitor, the CLI version of the GUI Monitor tab
# ---------------------------------------------------------------------------

def _bar(value, maximum, width, fill, empty):
    ratio = 0.0 if maximum <= 0 else max(0.0, min(1.0, value / maximum))
    filled = int(round(ratio * width))
    return fill * filled + empty * (width - filled)


def _spark(history, maximum, chars):
    out = []
    for value in history:
        ratio = 0.0 if maximum <= 0 else max(0.0, min(1.0, value / maximum))
        out.append(chars[int(round(ratio * (len(chars) - 1)))])
    return "".join(out)


def _usage_style(percent):
    return "ok" if percent < 60 else ("warn" if percent < 85 else "hot")


def _temp_style(celsius):
    return "ok" if celsius < 60 else ("warn" if celsius < 75 else "hot")


def _service_segment(state, unicode_ok=True):
    on, off = ("●", "○") if unicode_ok else ("*", "o")
    if state == "not installed":
        return (f"{off} not running", "dim")
    if state == "active":
        return (f"{on} running", "ok")
    return (f"{on} {state}", "hot")


def build_dashboard(data, config, services, history, width, fahrenheit=False,
                    unicode_ok=True, oled_present=True, host=""):
    """Return the dashboard as lines of (text, style) segments."""
    fill, empty = ("█", "░") if unicode_ok else ("#", ".")
    spark_chars = "▁▂▃▄▅▆▇█" if unicode_ok else "_.-=+*#@"
    bar_width = max(10, min(40, width - 44))
    spark_width = max(0, width - bar_width - 34)
    lines = []

    kit = KIT_NAMES.get(config.get_kit_type(), "kit type not set").split(":")[0]
    lines.append([(f" Freenove {kit}  {host}  {time.strftime('%Y-%m-%d %H:%M:%S')}", "title"),
                  ("   q quit  f °C/°F", "dim")])
    lines.append([("─" * (width - 1) if unicode_ok else "-" * (width - 1), "dim")])

    def metric(label, percent, scale, text, style, spark_key=None):
        row = [(f" {label:<5}", "bold"), (_bar(percent, scale, bar_width, fill, empty), style),
               (f" {text:<22}", "normal")]
        if spark_key and spark_width > 4:
            row.append((_spark(list(history[spark_key])[-spark_width:], scale, spark_chars), "dim"))
        lines.append(row)

    ram_text = f"{data['ram']:5.1f}%"
    if data.get("ram_gb"):
        ram_text += f"  {data['ram_gb'][0]:.1f}/{data['ram_gb'][1]:.1f} GB"
    disk_text = f"{data['disk']:5.1f}%"
    if data.get("disk_gb"):
        disk_text += f"  {data['disk_gb'][0]:.0f}/{data['disk_gb'][1]:.0f} GB"
    temp_value = data["temp"] * 9 / 5 + 32 if fahrenheit else data["temp"]
    temp_text = f"{temp_value:5.1f}{'°F' if fahrenheit else '°C'}"
    if data["fan_percent"] is None:
        fan_text, fan_percent = "n/a", 0
    else:
        fan_text, fan_percent = f"{data['fan_percent']:5.1f}%  {data['fan_duty']}/255", data["fan_percent"]

    metric("CPU", data["cpu"], 100, f"{data['cpu']:5.1f}%", _usage_style(data["cpu"]), "cpu")
    metric("RAM", data["ram"], 100, ram_text, _usage_style(data["ram"]))
    metric("Disk", data["disk"], 100, disk_text, _usage_style(data["disk"]))
    # Same scale as the GUI: a full bar is 80°C
    metric("Temp", data["temp"], 80, temp_text, _temp_style(data["temp"]), "temp")
    metric("Fan", fan_percent, 100, fan_text, "info")
    lines.append([("─" * (width - 1) if unicode_ok else "-" * (width - 1), "dim")])

    led = config.get_section('LED')
    led_mode = led.get('mode', 0)
    led_name = LED_MODES[led_mode] if 0 <= led_mode < len(LED_MODES) else "?"
    led_text = led_name
    if led_name in LED_MODES_USING_COLOR:
        led_text += f"  RGB {led.get('red_value', 0)},{led.get('green_value', 0)},{led.get('blue_value', 255)}"
    led_text += f"  brightness {led.get('brightness', 255)}"

    fan = config.get_section('Fan')
    fan_mode = fan.get('mode', 2)
    fan_name = FAN_MODES[fan_mode] if 0 <= fan_mode < len(FAN_MODES) else "?"
    temp_cfg = fan.get('temp_mode_config', {})
    if fan_name == "temp":
        fan_cfg = (f"temp  {temp_cfg.get('fan_temp_threshold_low', 45)}-{temp_cfg.get('fan_temp_threshold_high', 80)}°C"
                   f" -> duty {temp_cfg.get('fan_temp_mode_duty_low', 50)}-{temp_cfg.get('fan_temp_mode_duty_high', 200)}"
                   f"  hyst {temp_cfg.get('fan_temp_threshold_hyst', 3)}")
    elif fan_name == "manual":
        fan_cfg = f"manual  duty {fan.get('manual_mode_duty', 255)}/255"
    else:
        fan_cfg = "default  (firmware control)"

    oled = config.get_section('OLED')
    shown = [f"{i}:{oled.get(f'screen{i}', {}).get('display_time', 3.0):g}s" for i in (1, 2, 3)
             if oled.get(f'screen{i}', {}).get('is_run_on_oled', True)]
    oled_cfg = ("screens " + " ".join(shown)) if shown else "all screens off"
    if not oled_present:
        oled_cfg += "  (OLED not detected)"

    text_width = max(20, width - 6 - 16)
    for label, text, target in (("LED", led_text, "led"), ("Fan", fan_cfg, "fan"), ("OLED", oled_cfg, "oled")):
        lines.append([(f" {label:<5}", "bold"), (f"{text[:text_width - 1]:<{text_width}}", "normal"),
                      _service_segment(services.get(target, "unknown"), unicode_ok)])

    lines.append([])
    lines.append([(" Change settings from a shell:  python3 app_cli.py led --mode static --color 255 0 0", "dim")])
    lines.append([("                                python3 app_cli.py fan --mode manual --duty 180", "dim")])
    return lines


def read_service_states():
    return {target: (systemctl_state(SERVICES[target][1], "is-active")
                     if service_installed(target) else "not installed")
            for target in SERVICES}


def cmd_dashboard(args):
    import collections
    import locale
    import socket
    try:
        import curses
    except ImportError:
        fail("the curses module is not available, use 'monitor -w' instead")

    locale.setlocale(locale.LC_ALL, "")
    unicode_ok = not args.ascii and "utf" in (locale.getpreferredencoding(False) or "").lower()
    host = socket.gethostname()
    oled_present = oled_detected()
    history = {"cpu": collections.deque(maxlen=200), "temp": collections.deque(maxlen=200)}
    read_monitor()  # prime psutil's CPU counter, the first reading is always 0

    def run(screen):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        styles = {"normal": curses.A_NORMAL, "bold": curses.A_BOLD, "dim": curses.A_DIM,
                  "title": curses.A_BOLD | curses.A_REVERSE}
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
                background = -1
            except curses.error:
                background = curses.COLOR_BLACK
            for number, (name, color) in enumerate((("ok", curses.COLOR_GREEN), ("warn", curses.COLOR_YELLOW),
                                                    ("hot", curses.COLOR_RED), ("info", curses.COLOR_CYAN)), 1):
                curses.init_pair(number, color, background)
                styles[name] = curses.color_pair(number) | curses.A_BOLD
        for name in ("ok", "warn", "hot", "info"):
            styles.setdefault(name, curses.A_BOLD)

        screen.timeout(100)
        fahrenheit = args.fahrenheit
        services, last_services = {}, 0.0
        last_data, data, config = 0.0, None, None
        while True:
            now = time.time()
            if data is None or now - last_data >= args.interval:
                data = read_monitor()
                history["cpu"].append(data["cpu"])
                history["temp"].append(data["temp"])
                config = ConfigManager(CONFIG_FILE, interactive=False)
                last_data = now
            if now - last_services >= 5:
                services = read_service_states()
                last_services = now

            height, width = screen.getmaxyx()
            screen.erase()
            lines = build_dashboard(data, config, services, history, width, fahrenheit,
                                    unicode_ok, oled_present, host)
            for y, segments in enumerate(lines[:max(0, height - 1)]):
                x = 0
                for text, style in segments:
                    if x >= width - 1:
                        break
                    text = text[:width - 1 - x]
                    try:
                        screen.addstr(y, x, text, styles.get(style, curses.A_NORMAL))
                    except curses.error:
                        pass
                    x += len(text)
            screen.refresh()

            key = screen.getch()
            if key in (ord("q"), ord("Q"), 27):
                return
            if key in (ord("f"), ord("F")):
                fahrenheit = not fahrenheit
                data = None

    try:
        curses.wrapper(run)
    except KeyboardInterrupt:
        pass


def cmd_kit(args):
    if args.kit is None:
        config = load_config(interactive=False)
        kit = config.get_kit_type()
        print(f"Kit : {kit} ({KIT_NAMES[kit]})" if kit in KIT_NAMES else "Kit : not set")
        return
    config = ConfigManager(CONFIG_FILE, interactive=False)
    config.set_kit_type(args.kit)
    print(f"Kit set to {args.kit} ({KIT_NAMES[args.kit]})")
    # The LED pin depends on the kit type
    apply_changes("led", args.no_apply)


def cmd_led(args):
    changes = {}
    if args.mode is not None:
        changes['mode'] = parse_choice("LED mode", args.mode, LED_MODES)
    if args.color is not None:
        for name, value in zip(("red", "green", "blue"), args.color):
            changes[f'{name}_value'] = check_range(name, value, (0, 255))
    if args.brightness is not None:
        changes['brightness'] = check_range("brightness", args.brightness, (0, 255))

    if not changes and args.action in (None, "show"):
        print_led(load_config())
        return

    if changes:
        config = load_config()
        for key, value in changes.items():
            config.set_value('LED', key, value)
        config.save_config()
        print_led(config)
        if args.action is None:
            apply_changes("led", args.no_apply)
    if not run_action("led", args.action):
        sys.exit(1)


def cmd_fan(args):
    config = load_config()
    fan = config.get_section('Fan')
    temp = dict(fan.get('temp_mode_config', {}))
    changes = {}

    if args.mode is not None:
        changes['mode'] = parse_choice("fan mode", args.mode, FAN_MODES)
    if args.duty is not None:
        changes['manual_mode_duty'] = check_range("duty", args.duty, FAN_MANUAL_DUTY_RANGE)

    temp_args = {
        'fan_temp_threshold_low': (args.low_temp, "low-temp", FAN_LOW_TEMP_RANGE),
        'fan_temp_threshold_high': (args.high_temp, "high-temp", FAN_HIGH_TEMP_RANGE),
        'fan_temp_threshold_hyst': (args.hyst, "hyst", FAN_HYST_RANGE),
        'fan_temp_mode_duty_low': (args.low_duty, "low-duty", FAN_LOW_DUTY_RANGE),
        'fan_temp_mode_duty_high': (args.high_duty, "high-duty", FAN_HIGH_DUTY_RANGE),
    }
    temp_changed = False
    for key, (value, name, value_range) in temp_args.items():
        if value is not None:
            temp[key] = check_range(name, value, value_range)
            temp_changed = True
    if temp_changed:
        low = temp.get('fan_temp_threshold_low', 45)
        high = temp.get('fan_temp_threshold_high', 80)
        hyst = temp.get('fan_temp_threshold_hyst', 3)
        # Same rule as the +/- buttons in the GUI: low < high - hysteresis
        if low >= high - hyst:
            fail(f"low-temp ({low}) must be lower than high-temp - hyst ({high} - {hyst} = {high - hyst})")
        changes['temp_mode_config'] = temp

    if not changes and args.action in (None, "show"):
        print_fan(config)
        return

    if changes:
        for key, value in changes.items():
            config.set_value('Fan', key, value)
        config.save_config()
        print_fan(config)
        if args.action is None:
            apply_changes("fan", args.no_apply)
    if not run_action("fan", args.action):
        sys.exit(1)


def cmd_oled(args):
    config = load_config()
    oled = config.get_section('OLED')
    screens = {i: dict(oled.get(f'screen{i}', {})) for i in (1, 2, 3)}
    changed = False

    for screen in args.enable or []:
        screens[screen]['is_run_on_oled'] = True
        changed = True
    for screen in args.disable or []:
        if screen in (args.enable or []):
            fail(f"screen {screen} is both enabled and disabled")
        screens[screen]['is_run_on_oled'] = False
        changed = True
    for screen, seconds in args.time or []:
        if screen not in screens:
            fail(f"screen must be 1, 2 or 3 (got {screen})")
        if seconds < OLED_MIN_DISPLAY_TIME:
            fail(f"display time must be at least {OLED_MIN_DISPLAY_TIME}s (got {seconds})")
        screens[screen]['display_time'] = round(seconds, 1)
        changed = True
    if args.date_format is not None:
        screens[1]['data_format'] = parse_choice("date format", args.date_format, OLED_DATE_FORMATS)
        changed = True
    if args.time_format is not None:
        screens[1]['time_format'] = parse_choice("time format", args.time_format.replace("h", ""), OLED_TIME_FORMATS)
        changed = True
    if args.usage_order is not None:
        screens[2]['interchange'] = parse_choice("usage order", args.usage_order, OLED_USAGE_ORDERS)
        changed = True
    if args.fan_order is not None:
        screens[3]['interchange'] = parse_choice("fan order", args.fan_order, OLED_FAN_ORDERS)
        changed = True

    if not changed and args.action in (None, "show"):
        print_oled(config)
        return

    if args.action == "start" and not oled_detected():
        print("Warning: no OLED found at I2C address 0x3C/0x3D, the OLED task may fail to start.",
              file=sys.stderr)

    if changed:
        for i, screen in screens.items():
            oled[f'screen{i}'] = screen
        config.set_section('OLED', oled)
        config.save_config()
        print_oled(config)
        if args.action is None:
            apply_changes("oled", args.no_apply)
    if not run_action("oled", args.action):
        sys.exit(1)


def resolve_targets(targets):
    if not targets or "all" in targets:
        selected = ["led", "fan"]
        if oled_detected() or service_installed("oled"):
            selected.append("oled")
        return selected
    return list(dict.fromkeys(targets))


def cmd_service(args):
    ok = True
    for target in resolve_targets(args.targets):
        ok = run_action(target, args.command) and ok
    if not ok:
        sys.exit(1)


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="app_cli.py",
        description="Headless control for the Freenove Computer Case Kit Mini / Tower Cooler "
                    "(same settings and background services as the GUI).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Run 'app_cli.py <command> -h' for the options of each command.",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    actions = ["show", "start", "stop", "restart"]
    action_help = ("show: print settings (default); start: create/restart the background service "
                   "(also enabled at boot); stop: stop and remove the service; restart: apply settings")

    p = sub.add_parser("status", help="show all settings, service states and live data")
    p.add_argument("-F", "--fahrenheit", action="store_true", help="show temperature in °F")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("monitor", help="show CPU / RAM / disk / temperature / fan PWM")
    p.add_argument("-w", "--watch", action="store_true", help="keep printing until Ctrl+C")
    p.add_argument("-i", "--interval", type=float, default=1.0, help="seconds between updates (default 1)")
    p.add_argument("-F", "--fahrenheit", action="store_true", help="show temperature in °F")
    p.add_argument("--json", action="store_true", help="print one sample as JSON")
    p.set_defaults(func=cmd_monitor)

    p = sub.add_parser("dashboard", help="full-screen live monitor (like the GUI Monitor tab), q to quit")
    p.add_argument("-i", "--interval", type=float, default=1.0, help="seconds between updates (default 1)")
    p.add_argument("-F", "--fahrenheit", action="store_true", help="start with temperature in °F (key f toggles)")
    p.add_argument("--ascii", action="store_true", help="draw with ASCII only (for terminals without UTF-8)")
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("help", help="show the most common commands")
    p.set_defaults(func=lambda args: print(QUICK_HELP))

    p = sub.add_parser("led", help="LED strip settings and service",
                       description="Modes: " + ", ".join(f"{i}={m}" for i, m in enumerate(LED_MODES)) +
                                   ". Color is used by: " + ", ".join(sorted(LED_MODES_USING_COLOR)) + ".")
    p.add_argument("action", nargs="?", choices=actions, help=action_help)
    p.add_argument("-m", "--mode", help="LED mode, name or number")
    p.add_argument("-c", "--color", type=int, nargs=3, metavar=("R", "G", "B"), help="color, 0-255 each")
    p.add_argument("-b", "--brightness", type=int, help="brightness 0-255")
    p.add_argument("--no-apply", action="store_true", help="only save, do not restart a running service")
    p.set_defaults(func=cmd_led)

    p = sub.add_parser("fan", help="fan settings and service",
                       description="Modes: " + ", ".join(f"{i}={m} ({FAN_MODE_DESC[m]})" for i, m in enumerate(FAN_MODES)) + ".")
    p.add_argument("action", nargs="?", choices=actions, help=action_help)
    p.add_argument("-m", "--mode", help="fan mode, name or number")
    p.add_argument("-d", "--duty", type=int, help="manual mode duty 0-255")
    p.add_argument("--low-temp", type=int, help="temp mode: fan starts at this °C (0-50)")
    p.add_argument("--high-temp", type=int, help="temp mode: full speed at this °C (50-100)")
    p.add_argument("--hyst", type=int, help="temp mode: hysteresis °C (1-5)")
    p.add_argument("--low-duty", type=int, help="temp mode: duty at low-temp (0-100)")
    p.add_argument("--high-duty", type=int, help="temp mode: duty at high-temp (101-255)")
    p.add_argument("--no-apply", action="store_true", help="only save, do not restart a running service")
    p.set_defaults(func=cmd_fan)

    p = sub.add_parser("oled", help="OLED settings and service",
                       description="Screens: " + ", ".join(f"{i}={d}" for i, d in OLED_SCREEN_DESC.items()) + ".")
    p.add_argument("action", nargs="?", choices=actions, help=action_help)
    p.add_argument("--enable", type=int, nargs="+", choices=[1, 2, 3], metavar="N", help="show screen(s) N")
    p.add_argument("--disable", type=int, nargs="+", choices=[1, 2, 3], metavar="N", help="hide screen(s) N")
    p.add_argument("--time", type=float, nargs=2, action="append", metavar=("N", "SECONDS"),
                   help="display time of screen N (>= 0.5s), may be repeated")
    p.add_argument("--date-format", help="screen 1 date format: " + "/".join(OLED_DATE_FORMATS))
    p.add_argument("--time-format", help="screen 1 clock: 24 or 12")
    p.add_argument("--usage-order", help="screen 2 order: " + " | ".join(OLED_USAGE_ORDERS))
    p.add_argument("--fan-order", help="screen 3 order: " + " | ".join(OLED_FAN_ORDERS))
    p.add_argument("--no-apply", action="store_true", help="only save, do not restart a running service")
    p.set_defaults(func=cmd_oled)

    for name, text in (("start", "start (and enable at boot) background services"),
                       ("stop", "stop and remove background services"),
                       ("restart", "restart background services to apply settings")):
        p = sub.add_parser(name, help=text)
        p.add_argument("targets", nargs="*", choices=["led", "fan", "oled", "all"],
                       help="default: all (oled only if detected or installed)")
        p.set_defaults(func=cmd_service)

    p = sub.add_parser("kit", help="show or set the kit type (1=FNK0108, 2=FNK0113)")
    p.add_argument("kit", nargs="?", type=int, choices=[1, 2])
    p.add_argument("--no-apply", action="store_true", help="only save, do not restart a running LED service")
    p.set_defaults(func=cmd_kit)

    p = sub.add_parser("config", help="print app_config.json")
    p.set_defaults(func=cmd_config)

    return parser


SETTING_OPTIONS = ("mode", "color", "brightness", "duty", "low_temp", "high_temp", "hyst",
                   "low_duty", "high_duty", "enable", "disable", "time", "date_format",
                   "time_format", "usage_order", "fan_order")


def needs_root(args):
    """Anything that writes the config or touches systemd needs root (like run_app.sh)."""
    if args.command in ("start", "stop", "restart"):
        return True
    if args.command == "kit":
        return args.kit is not None
    if args.command in ("led", "fan", "oled"):
        return (args.action not in (None, "show") or
                any(getattr(args, name, None) is not None for name in SETTING_OPTIONS))
    return False


QUICK_HELP = """
Common commands (run from this folder):
  python3 app_cli.py status                          show everything
  python3 app_cli.py dashboard                       full-screen live monitor, q to quit
  ./tmux_dashboard.sh                                tmux: dashboard + shell + service logs
  python3 app_cli.py monitor -w                      live CPU / RAM / disk / temp / fan, one line each
  python3 app_cli.py kit 1                           set kit type: 1=FNK0108, 2=FNK0113
  python3 app_cli.py fan --mode temp --low-temp 45 --high-temp 75
  python3 app_cli.py fan --mode manual --duty 180    fan modes: temp / manual / default
  python3 app_cli.py led --mode rainbow              led modes: rainbow gradual breathing blink
  python3 app_cli.py led --mode static --color 255 0 0 -b 128      rotate following static code close
  python3 app_cli.py oled --time-format 12
  python3 app_cli.py start all                       start background tasks (also run at boot)
  python3 app_cli.py stop all                        stop background tasks and remove from boot
  python3 app_cli.py <command> -h                    all options of a command
"""


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.command is None:
        # No command: show the current state and how to use the tool
        cmd_status(argparse.Namespace(fahrenheit=False))
        print(QUICK_HELP)
        return
    if getattr(args, "time", None):
        times = []
        for n, seconds in args.time:
            if not n.is_integer():
                parser.error(f"--time: screen number must be 1, 2 or 3 (got {n})")
            times.append((int(n), seconds))
        args.time = times
    if needs_root(args):
        ensure_root()
    args.func(args)


if __name__ == "__main__":
    main()
