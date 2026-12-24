# TOP TB74 / 104U research notes

## What the available documentation confirms

The TOPVME TB74 currency/DIP-setting sheet is titled **“TB74 Protocol for RS232 104U / Pulse”** and identifies a DIP option for selecting RS232 rather than pulse output. The same sheet shows that pulse output can be configured by denomination and pulse count. It instructs users to power-cycle/reset the acceptor after DIP changes. The sheet is currency- and configuration-specific; it does **not** itself contain the complete byte-level communication specification.

The TOP TB74 installation manual lists pulse, RS232 and ccTalk variants and separate harnesses. It identifies inhibit+ and inhibit− on the listed harness diagram. Harness part number, exact pinout, signal voltage, active polarity, and the firmware/hardware revision must be checked against the actual unit before wiring. Never connect a true bipolar RS232 line directly to ESP32 GPIO; use the correct interface/harness and a suitable transceiver such as MAX3232 when the signal is true RS232.

A separate ICT “ICT Protocol For RS232” document describes 9600 baud, asynchronous 8 data bits, even parity, 1 stop bit (8E1), and command/event values such as power-up `0x80`, bill validation `0x81`, bill-type values `0x40..0x44`, accept `0x02`, reject `0x0F`, hold `0x18`, enable `0x3E`, disable `0x5E`, status poll `0x0C`, and reset `0x30`. This is a protocol reference, **not a TOPVME-issued confirmation** that every TB74 RS232/104U firmware revision implements every ICT command identically.

## Firmware mode in this project

The firmware provides an opt-in `TB74_104U` serial mode using 9600 8E1 by default, five configurable bill-code amount mappings (`0x40..0x44`), event queueing, basic startup/status parsing, and enable/disable/reset/poll commands. It is not selected by default. Set the acceptor DIP to the RS232/104U interface as described by the exact TOPVME sheet, select TB74 mode in the app, configure all denomination mappings, and verify raw traffic and accept/reject behavior using the exact harness/manual before accepting money.

Do not interpret the five `0x40..0x44` entries as a universal currency table: map the denomination codes to the actual enabled notes shown by the validator's regional DIP/currency setup. Unmapped codes are rejected in the sample firmware. A production deployment still needs bench verification of UART electrical levels, parity, handshake, bill stack/reject outcome, power-up sequence, and the exact TB74 revision.

## Captive portal and coin bridge constraints

The RouterOS-hosted page accepts one voucher code, validates it against the LAN backend, then fills hidden RouterOS username/password fields and submits to `$(link-login-only)`. The code is a customer-facing bearer credential; the backend returns the mapped RouterOS credentials to a browser that presents that code. Use an isolated kiosk LAN, HTTPS where possible, short voucher validity, and RouterOS Walled Garden access only to the required backend host/port and Hotspot assets.

The portal's **Start coin purchase** button creates a backend session. The authenticated Android admin app must remain logged in, RouterOS-online, Bluetooth-connected to the ESP32, and active as the SPP bridge; it polls and binds the session to the ESP32. A webpage cannot itself open Android Bluetooth Classic SPP. Android captive-portal popups are initiated by the operating system when it detects a captive network; a website cannot force an OS popup after an arbitrary user action.

Configure the backend's `CORS_ORIGINS` to include the exact RouterOS portal origin (for example `http://192.168.88.1`) and add only the backend host/port required by the portal to the RouterOS Walled Garden. The sample page's `BACKEND_BASE` must be set to the backend's reachable LAN URL. Keep the Android-to-ESP32 bridge running. Without it, the portal can validate already-issued codes but cannot collect coin pulses or deliver newly generated voucher codes.

## Sources

- TOPVME, TB74 “Protocol for RS232 104U / Pulse,” currency/DIP-setting PDF: <https://www.topvme.com/index.php/files/163/%E6%8C%87%E6%92%A5%E8%A8%AD%E5%AE%9A%E6%96%87%E4%BB%B6/244/TB74DipSettingTaiwanNTD4100-1000RS232104U-U-75-75-150-150.pdf>
- TOP TB74 installation manual (interface/harness and inhibit diagrams; manual mirror): <https://www.manualslib.com/manual/3931142/Top-Tb74.html>
- ICT, “ICT Protocol For RS232” (cross-reference only; not TOPVME compatibility certification): <https://mekatronik.org/forum/attachments/ict-protocol-pdf.39951/>
