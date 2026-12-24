# ESP32 Voucher Control System — v0.4.2+6

Source bundle for an Android Flutter admin UI, FastAPI backend, MikroTik RouterOS Hotspot integration, captive portal templates, and ESP32 Classic Bluetooth SPP firmware.

## Architecture and security

- Android app talks to the backend over Wi-Fi/LAN and to the ESP32 over Bluetooth Classic SPP.
- Backend stores RouterOS API credentials encrypted at rest using `TOKEN_KEY`. Protect the SQLite file and key; firewall RouterOS API to the backend host, use TLS/API-SSL where supported, and use a dedicated least-privilege RouterOS account.
- Captive portal accepts one voucher code, validates it against the backend, then submits the mapped credentials to MikroTik Hotspot. Android's captive network assistant may open the portal when it detects the hotspot; a webpage cannot force the OS to open a popup after an arbitrary tap.
- Original ESP32 (Bluetooth Classic) only; ESP32-C3/S3 need a different transport implementation.
- Coin inputs require isolation. True RS-232 signal levels must not connect directly to ESP32 GPIO; use the correct acceptor harness and suitable RS-232 transceiver (e.g. MAX3232). Physical validator inhibit outputs are disabled by default (`*_INHIBIT_PIN -1`); verify wiring and active polarity for the exact hardware.

## Backend

First-run demo login: **`admin` / `VoucherAdmin2026!`**. Change it immediately. The Windows installer creates a private `.env` with a random token key; do not expose/share that folder.

Python 3.10+ recommended:

```sh
cd backend
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export ADMIN_PASSWORD='use-a-unique-long-secret-here'
export TOKEN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uvicorn main:app --host 0.0.0.0 --port 8080
```

Open the app at the backend LAN URL, e.g. `http://192.168.1.100:8080`. The initial account hash is saved in SQLite; use the app account icon to change it. Do not expose the API publicly without HTTPS, firewalling, and a production-grade deployment.

RouterOS: enable API/API-SSL, create a restricted account, firewall access to the backend host, and configure host/user/password/port in the app. Hotspot profiles must already exist. The backend reports failed provisioning as pending; retry via Test/Sync and reconcile any partial RouterOS changes.

## Voucher and payment flow

Coin/bill pulse events are calibrated on ESP32, assigned unique IDs and persisted in an NVS outbox (up to 8 unacknowledged events). The signed-in Android app bridges them to FastAPI and keeps a local retry queue. FastAPI deduplicates event IDs and provisions a voucher when a plan price is reached. RouterOS must be online before credit is recorded; pending sync vouchers are not delivered as usable codes until RouterOS provisioning succeeds. Phone/ESP32/backend must remain connected for live handling. Idle-based customer-session separation is heuristic, not a physical vend-confirm signal; public kiosk use needs a tested refund, timeout and reconciliation policy.

Configure voucher plans in the app's Vouchers tab (RouterOS profile plus price in minor currency units, e.g. centavos). Sales analytics group payments by day/week/month/year. RouterOS logs appear in the Vouchers tab. The cloud button tests RouterOS connectivity and retries pending voucher sync.

## Captive portal and coin-purchase bridge

Copy `portal/login.html`, `portal/logout.html`, and `portal/portal.css` into the MikroTik Hotspot files directory. The login page presents one voucher-code input, calls the public code-validation endpoint, and submits hidden username/password fields to the RouterOS Hotspot login URL. The code acts as a bearer credential; someone who obtains it can use the voucher.

For the portal's browser-to-backend requests:

1. Set `BACKEND_BASE` near the top of `portal/login.html` to a reachable backend URL such as `http://192.168.1.100:8080`.
2. Start the backend with `CORS_ORIGINS` containing the exact portal origin (e.g. `http://192.168.88.1`; include the actual scheme/host/port used by your RouterOS page).
3. Add the backend IP/port to RouterOS Walled Garden and firewall rules so unauthenticated hotspot clients can reach only the portal assets and required API host/port. Keep this separate from the restricted admin network.
4. The **Start coin purchase** button opens a backend kiosk session. The signed-in Android admin app must stay awake, logged in, RouterOS-online, and Bluetooth-connected to the ESP32. It binds that session over SPP; ESP32 payment events are associated with the session; the portal polls for status and displays a voucher code only after RouterOS sync completes. Without the Android bridge, a portal page cannot reach ESP32 Bluetooth Classic or create new coin-payment credits.

Android/iOS captive-login windows are OS-controlled. The portal template cannot guarantee a popup on every device, so test RouterOS macros and captive detection on the target router/phone.

## TOP TB74 RS-232 / 104U mode — important compatibility caveat

Firmware includes an **optional, not vendor-certified** `TB74_104U` mode, 9600 8E1 default, configurable five bill-code mappings (`0x40..0x44`), and basic enable/disable/reset/status operations. TOPVME's TB74 DIP sheet identifies RS232 104U/Pulse selection but does not provide a complete byte-level protocol. The implementation's command/event byte reference comes from a separate ICT 104U document; TOPVME has not confirmed that every TB74 revision/harness implements it identically. This must be bench-verified against the exact bill acceptor revision, harness, voltage levels, DIP configuration and inhibit polarity before accepting bills. Configure each code/denomination to match the local currency setup; zero disables a mapping. See [TB74_104U_RESEARCH.md](docs/TB74_104U_RESEARCH.md).

## Flutter, Android and firmware

The GitHub Actions workflow and `BUILD_ANDROID.bat` use `android/app/src/main/AndroidManifest.xml` and locate `MainActivity.kt` under `android/app/src/main/kotlin`; the erroneous extra `src/main/Main/` directory is not used. Use GitHub Actions or run `BUILD_ANDROID.bat` on Windows with Flutter and Android SDK installed. Manual build: `flutter pub get`, `flutter analyze`, `flutter build apk --release`.

Pair Android with `ESP32-Voucher` in Bluetooth settings first and allow Nearby devices permission on Android 12+. Update the default LAN URL to your backend. Hardware switches send commands over SPP; backend desired state is not proof of physical actuation. If using HTTP on an isolated LAN, configure Android cleartext policy; use HTTPS in production.

Open `firmware/` with PlatformIO (`pio run -e esp32dev -t upload`) or Arduino IDE with ArduinoJson 7 and an ESP32 core that includes `BluetoothSerial`. Default pins: coin pulse GPIO27, bill pulse GPIO26, printer UART1 RX33/TX25, bill UART2 RX16/TX17. Coin/bill pulse mappings persist in NVS. Generic `BILL:<minor-unit>` ASCII mode is a test frame, not a universal acceptor protocol. Thermal printer support is basic ESC/POS; verify paper width, baud, cutter and command support.

## Windows backend install

Extract on a Windows PC with Python 3.10+, run `INSTALL_AND_RUN.bat`, and permit TCP 8080 only on the trusted admin LAN. It creates a virtual environment, installs dependencies, writes first-run `.env`, and starts the API. Change the default login after setup. Build/install the Flutter APK separately.

## Validation status

Backend syntax and API tests are run in this environment. Flutter/Dart, Android SDK, PlatformIO/Arduino CLI, physical ESP32, RouterOS, bill/coin acceptors and printer were unavailable, so app/firmware builds and live hardware integration could not be validated here. This is an integration scaffold, not a claim of zero bugs or production certification. Review wiring, API permissions, voucher policy and local regulations before deployment.

For Filipino LAN setup, Bluetooth pairing, RouterOS configuration and payment flow, see [LOCAL_LAN_SETUP_TL.md](LOCAL_LAN_SETUP_TL.md).


**Cash overpayment limitation:** each payment session currently issues at most one voucher per threshold crossing; any amount above that plan price remains as backend credit, and the portal does not yet print change or automatically issue multiple vouchers. Configure coin/bill denominations and plan prices so customers can pay exact amounts, or define an operator refund/reconciliation process before accepting cash.
