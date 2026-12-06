# Power system (Ryobi 18V)

Installed 2026-11-19 by Stacey. This replaces the USB power bank that ran the wheel motors.

## Source

- Ryobi ONE+ 18V **PBP004, 4 Ah (about 72 Wh)**, the normal battery.
- Ryobi PBP003, 2 Ah (about 36 Wh), the spare.
- A Ryobi battery adapter with a switch, a fuse and 12 AWG leads feeds all three rails.

## Rails

| Rail | Converter | Feeds | Set to |
|---|---|---|---|
| Logic | Klnuoxj 8-32V to 5V 5A USB-C buck ([Amazon B0CRVW7N2J](https://www.amazon.com/dp/B0CRVW7N2J)), fixed output | Pi 5; the Nano is powered from the Pi over USB | 5 V nominal (Stacey reports about 5.1 V) / 5 A, dedicated to the Pi |
| Wheels | XL4015 #1 (adjustable buck) | DRV8833 to both wheel motors | 6.0 V to start |
| Servos | XL4015 #2 (adjustable buck) | the original Meccanoid smart servos | 5.0 V |

A third XL4015 is on hand as a spare. The Arduino Nano and DRV8833 were already installed.

## Status and checks

- Stacey confirmed on 2026-11-19 that the Pi 5's dedicated 5V USB-C buck is working well, the servo buck is fixed at 5 V, and the wheel buck is tuned to 6 V. Everything was working on the first day. `usb_max_current_enable=1` is set in `/boot/firmware/config.txt`.
- Watch for undervoltage with `vcgencmd get_throttled` (0x0 is clean) or the **Pi 5 health** card in Home Assistant. On 2026-11-17, before this change, it read 0x0.
- The wheel rail starts at 6 V. If you raise it, stay inside the DRV8833 range (2.7 to 10.8 V) and the motors' rating. Any speed change from the new rail shows up through the existing Drive speed slider; nothing in code depends on the supply voltage.
- `/state` still reports `battery_v` as empty. Nothing measures the pack voltage yet.

## Safety

STOP, the heartbeat trip (5 s) and ESTOP work the same as before. They cut drive commands in software and don't switch off power. The adapter's switch is the hardware power cut.
