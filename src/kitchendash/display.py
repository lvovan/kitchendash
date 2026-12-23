from __future__ import annotations

import sys
import time
from pathlib import Path

import serial
from PIL import ImageChops

from .config import Config

# The unmodified upstream driver uses absolute 'library' imports.
sys.path.insert(0, str(Path(__file__).parent / "vendor"))
from library.lcd.lcd_comm import Orientation  # noqa: E402
from library.lcd.lcd_comm_rev_c import Command, LcdCommRevC  # noqa: E402


class BoundedRevC(LcdCommRevC):
    """Use upstream framing, but fail explicitly instead of exiting/retrying forever."""

    def openSerial(self):
        port = self.com_port
        if port == "AUTO":
            port = self.auto_detect_com_port()
        if not port:
            raise OSError("USB display not found")
        self.hello_attempts = 0
        self.lcd_serial = serial.Serial(
            port,
            115200,
            timeout=2,
            write_timeout=15,
            rtscts=True,
            exclusive=True,
        )

    def _send_command(self, cmd, *args, **kwargs):
        if cmd == Command.HELLO:
            self.hello_attempts += 1
            if self.hello_attempts > 3:
                raise OSError("USB display handshake timed out")
        return super()._send_command(cmd, *args, **kwargs)

    def WriteLine(self, line):
        if self.lcd_serial.write(line) != len(line):
            raise OSError("Incomplete USB display write")

    def ReadData(self, readSize):
        result = self.lcd_serial.read(readSize)
        if not result:
            raise OSError("USB display did not acknowledge the frame")
        return result


# Above this share of changed pixels, one full frame is cheaper than a partial write.
PARTIAL_MAX_AREA = 0.5
# Periodically resend everything so a missed partial write cannot persist on screen.
FULL_FRAME_SECONDS = 3600
# After the handshake, the Rev C screen reboots itself after ~10 s without traffic.
KEEPALIVE_SECONDS = 4


class Display:
    def __init__(self, config: Config):
        self.config = config
        self.device: BoundedRevC | None = None
        self.brightness: int | None = None
        self.shown = None
        self.full_at = 0.0
        self.sent = 0.0

    def keepalive_in(self) -> float | None:
        """Seconds until the open screen needs traffic, or None when it is not open."""
        if self.device is None:
            return None
        return self.sent + KEEPALIVE_SECONDS - time.monotonic()

    def keepalive(self):
        if self.device is None or time.monotonic() < self.sent + KEEPALIVE_SECONDS:
            return
        try:
            self.device._send_command(Command.QUERY_STATUS, readsize=1024)
            self.sent = time.monotonic()
        except (OSError, serial.SerialException):
            self.close()
            raise

    def show(self, image, brightness: int, *, force_full: bool = False):
        """Send a full frame when required, otherwise send only changed pixels."""
        try:
            if self.device is None:
                self.device = BoundedRevC(self.config.display.port, 480, 800)
                self.device.InitializeComm()
                self.device.ScreenOn()
                orientation = (
                    Orientation.REVERSE_LANDSCAPE
                    if self.config.display.reverse
                    else Orientation.LANDSCAPE
                )
                self.device.SetOrientation(orientation)
            if self.brightness != brightness:
                self.device.SetBrightness(brightness)
                self.brightness = brightness
                self.sent = time.monotonic()
            now = time.monotonic()
            box = None
            if not force_full and self.shown is not None and now < self.full_at:
                box = ImageChops.difference(self.shown, image).getbbox()
                if box is None:
                    return
                width, height = box[2] - box[0], box[3] - box[1]
                if width * height > PARTIAL_MAX_AREA * image.width * image.height:
                    box = None
            if box is None:
                self.device.DisplayPILImage(image)
                self.full_at = now + FULL_FRAME_SECONDS
            else:
                self.device.DisplayPILImage(image.crop(box), box[0], box[1])
            self.shown = image.copy()
            self.sent = time.monotonic()
        except (OSError, serial.SerialException):
            self.close()
            raise

    def close(self):
        device = self.device
        self.device = None
        self.brightness = None
        self.shown = None
        if device is not None:
            device.closeSerial()
