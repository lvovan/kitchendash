from __future__ import annotations

import sys
from pathlib import Path

import serial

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


class Display:
    def __init__(self, config: Config):
        self.config = config
        self.device: BoundedRevC | None = None
        self.brightness: int | None = None

    def show(self, image, brightness: int):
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
            self.device.DisplayPILImage(image)
        except (OSError, serial.SerialException):
            self.close()
            raise

    def close(self):
        device = self.device
        self.device = None
        self.brightness = None
        if device is not None:
            device.closeSerial()
