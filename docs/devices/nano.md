# Arduino Nano (motor/servo controller)

| | |
|---|---|
| Board | Nano clone, CH340 USB-serial |
| Attached to | Pi 5 at `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` |
| Owner | **Only** `motion-safety` (`pi/safety.py`) opens this port |
| Firmware | [`firmware/brain_fw/brain_fw.ino`](../../firmware/brain_fw/brain_fw.ino), recovered 2026-11-19 from the old Pi 3 (`~/brain_fw/`, dated 2026-10-24). Its commands match what runs today; not re-flashed to confirm |

## Pin map (from brain_fw.ino)

| Pin | Use |
|---|---|
| D0, D1 | USB serial to the Pi (115200) |
| D2 | Left arm servo chain (`la0` shoulder, `la1` elbow) |
| D3 | Right arm servo chain (`ra0` shoulder, `ra1` elbow) |
| D4 | Head LED chain |
| D5, D6 | Left wheel (D6 forward PWM, D5 reverse PWM) |
| D9, D10 | Right wheel (D9 forward PWM, D10 reverse PWM) |
| D7 | Front sonar trig |
| D8 | Front sonar echo |
| D11 | Rear sonar trig (HC-SR04 on the back of the left shoulder, added 2026-11-19) |
| D12 | Rear sonar echo (5 V straight to the Nano, no divider) |
| Free | D13 (onboard LED), A0 to A5 (usable as digital). A6/A7 are analog input only and can't run a sonar |

`C` reply digits, in order: left shoulder, left elbow, right shoulder, right elbow, head LED. So `C 10111` means the left elbow did not answer at that moment.

Firmware guards: `WDSTOP` zeroes the wheels if no `D` arrives for 500 ms; `SONARSTOP` zeroes them when both wheels go forward and the front sonar reads under 15 cm; `REARSTOP` does the same when both wheels reverse and the rear sonar reads under 15 cm (each checked every 60 ms, only in its own direction). `B` returns `B <cm>` from the rear sonar, like `S` for the front.

## Flashing

The Pi 5 cannot flash this Nano: its avrdude never syncs with the bootloader, even with a manual reset. Flash from the old Pi 3 (`admin@<old-pi3-ip>`), which has `~/bin/arduino-cli` and the MeccanoidForArduino library:

1. Stop nothing on the Pi 5; just move the Nano USB cable to the Pi 3.
2. `~/bin/arduino-cli compile --fqbn arduino:avr:nano:cpu=atmega328old --output-dir out .` in the sketch folder.
3. avrdude from `~/.arduino15/packages/arduino/tools/avrdude/*/` with `-p atmega328p -c arduino -P /dev/ttyUSB0 -b 115200 -U flash:w:out/<sketch>.ino.hex:i` (115200 works, so the board has the new bootloader).
4. Move the cable back to the Pi 5 and restart `motion-safety` (user unit) and `meccanoid-gamepad`.

Rollback image of the pre-rear-sonar flash: `C:\Users\YOUR_USER\meccanoid\backups\nano-flash-before-rear-sonar-20261119.hex` on my-windows-pc (also `~/brain_fw_rear/nano-backup-20261119.hex` on the Pi 3); write it back with `-U flash:w:<file>:i`.

Commands seen in use: `C` (servo chain check, healthy = `C 11111`), `S` (sonar), `D <l> <r>` (drive), `X` (stop). It replies `READY` on reset. The elbows show up about 1 s after a reset.

Meccanoid smart servos use a proprietary one-wire protocol, which is why a PCA9685 board isn't used.

Pending: timing work (v2.1 step 5) is deferred until servo testing is allowed again.

## Motors (open, 2026-11-06)

From rest, the owner heard the motors buzz until the wheels were lifted off the ground. That is an open problem. These facts are recorded. They are not a measured cause.

- The Nano firmware source is now in `firmware/brain_fw/` (recovered 2026-11-19).
- Since 2026-11-19 the motor driver is a DRV8833 fed by a 6 V XL4015 rail from the Ryobi 18V battery ([power.md](power.md)). The voltage at the motors under load has not been measured yet.
- `/state` reports `battery_v` as empty. A weak battery is a guess, not a confirmed cause.
- The number 255 in `D <l> <r>` is only the software clamp in `safety.py`. It does not prove the motors got full voltage or current.
- Sonar used to be read on the forward tick, and that read could wait up to 0.5 s before `D`. It now runs beside the drive loop with a short wait. A fresh close reading is a hint for the explorer to reverse, not a command to zero the wheels. A missing reading is ignored. That wait was not measured as the reason for the buzz.
- A "reverse if nothing moves for 10 s" behavior was not built. The robot has no wheel sensor, and the camera and depth hint do not report motion. `drive_sent` is the command, not proof the wheels turned. Sonar is only an obstacle distance.

There is no rear sensor in these docs, so a reverse move would not have a documented obstacle check behind the robot.

- 2026-11-19: Power moved to a Ryobi 18V battery. The wheels run on a 6 V XL4015 rail into the DRV8833, and the Nano is powered from the Pi over USB. See [power.md](power.md).
