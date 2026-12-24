# Pagbukas at pag-bind ng dashboard sa local Wi-Fi/LAN — v0.4.2+6

## A. Ihanda ang backend host

1. Pumili ng laging naka-on na PC/mini-PC sa parehong LAN ng admin Android at MikroTik. **Hindi backend server ang ESP32**; hiwalay na host ang kailangan. Mas ligtas kung admin SSID/VLAN ito, hindi public/guest hotspot.
2. Sa `backend/`, gumawa ng Python virtual environment at mag-install ng `requirements.txt`.
3. Sa unang run, magtakda ng sariling password at persistent token key:
   ```sh
   export ADMIN_USER=admin
   export ADMIN_PASSWORD='palitan-ng-malakas-na-password'
   export TOKEN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
   export CORS_ORIGINS='http://192.168.88.1'
   uvicorn main:app --host 0.0.0.0 --port 8080
   ```
   Palitan ang CORS origin ng eksaktong origin ng RouterOS portal (scheme, host at port). Sa Windows PowerShell, itakda ang katumbas na `$env:ADMIN_USER`, `$env:ADMIN_PASSWORD`, `$env:TOKEN_KEY`, at `$env:CORS_ORIGINS` bago patakbuhin ang `uvicorn`.
4. Panatilihing pareho ang `TOKEN_KEY` at backend data folder kapag nag-restart. Huwag ilagay ang `.token_key`, `.initial_admin_password`, database o credentials sa public repository.
5. Alamin ang host IPv4 address (`ipconfig` sa Windows; `ip addr` sa Linux). Payagan ang TCP 8080 sa host firewall mula lamang sa mga kinakailangang subnet. Subukan ang `http://<backend-ip>:8080/health`. Huwag i-port-forward sa internet.

## B. I-bind ang Android app sa backend

1. Buuin/i-install ang Flutter app; GitHub Actions at `BUILD_ANDROID.bat` ngayon ay gumagamit ng tamang `android/app/src/main/AndroidManifest.xml` path at naghahanap ng `MainActivity.kt` sa Kotlin source tree. Walang `src/main/Main/` subdirectory na kailangan.
2. Sa login screen, ilagay ang backend LAN URL, hal. `http://192.168.1.100:8080`, at admin login. Default lamang sa bagong demo install ang `admin` / `VoucherAdmin2026!`; palitan agad. Login token ay nasa app memory, kaya mag-login muli pagkaraang i-restart ang app.
3. Dapat naaabot ng phone ang backend host. Kung naka-hotspot guest network, maaaring harangin ng client isolation ang access. Gumamit ng admin SSID/VLAN o makitid na firewall exception.
4. Sa dashboard, subukan ang RouterOS status. Voucher/hardware changes ay nangangailangan ng active Bluetooth SPP connection para maisend din sa ESP32.

## C. I-configure ang RouterOS API at Hotspot

1. I-enable ang API-SSL kung available (karaniwang 8729) o API (8728). Gumawa ng dedicated least-privilege account, payagan lamang ang backend host IP sa firewall/services, at tiyaking umiiral ang Hotspot profiles.
2. Sa app, ilagay ang router host, API account/password, port at TLS setting. Pindutin ang Test/Sync. Ang naka-save na config ay hindi garantiya ng online connection; suriin ang test result at `router_synced`.
3. Kopyahin ang `portal/login.html`, `portal/logout.html`, at `portal/portal.css` sa MikroTik Hotspot files. Sa `portal/login.html`, itakda ang `BACKEND_BASE` sa backend URL na naaabot ng mga hotspot client, hal. `http://192.168.1.100:8080`.
4. Sa RouterOS Walled Garden/firewall, pahintulutan ang hindi pa naka-login na hotspot client na maabot lamang ang backend host/port na kailangan ng portal at ang lokal na Hotspot files. Huwag buksan ang buong admin subnet o API service sa guest users. I-set ang backend `CORS_ORIGINS` sa eksaktong portal page origin, hal. `http://192.168.88.1`; kung hindi tugma ang origin o hindi reachable ang backend mula sa guest client, mabibigo ang validation/payment status fetch.
5. Ang login page ay may iisang **voucher code** field. Ipinapadala ang code sa backend validation API; kung enabled at matagumpay nang na-sync sa RouterOS ang voucher, itinatakda ng page ang nakatagong Hotspot username/password at nagsa-submit sa `$(link-login-only)`. Hindi hinihingi sa customer ang username/password. Ituring ang code na bearer secret—sinumang may code ay maaaring gumamit nito.
6. Android/iOS captive assistant ay binubuksan ng operating system kapag nadetect nito ang captive network; hindi kayang pilitin ng HTML page na mag-popup sa arbitraryong tap. Subukan ang RouterOS macros at OS behavior sa target phone/router.

## D. I-pair at i-configure ang ESP32

1. I-flash `firmware/esp32_voucher.ino` sa original ESP32. Default pins: coin pulse GPIO27, bill pulse GPIO26, thermal UART1 RX33/TX25 9600, bill UART2 RX16/TX17 9600. Gumamit ng isolation/level shifting para sa pulse inputs.
2. Para sa RS-232, gamitin ang tamang harness/transceiver (hal. MAX3232 kung totoong bipolar RS-232) at huwag ikabit nang direkta sa GPIO. Suriin ang eksaktong pinout, logic level at inhibit polarity sa manual.
3. I-pair ang `ESP32-Voucher` sa Android Bluetooth settings; sa app > ESP32 tab, piliin ang paired device at basahin ang status.
4. Coin/pulse calibration: `Start coin`, magpasok ng isang coin, `Finish & map`, ilagay ang halaga sa minor units (hal. centavos). Gawin din ito para sa bill acceptor na naka-PULSE mode. Huwag mag-calibrate gamit ang aktuwal na bayad sa production.
5. Para sa TOP TB74, ilagay ang exact device sa **RS232/104U DIP mode ayon sa regional TOPVME sheet**, i-reset/power-cycle ayon sa dokumentasyon, piliin ang `TOP TB74 104U setup` sa app, at ilagay ang mapping para sa limang bill codes na `0x40..0x44`. Ang `0` ay disabled mapping; itugma ang ibang halaga sa denomination ng mismong currency/DIP configuration. May `TB74 reset` at `TB74 status` controls.
6. **Compatibility warning:** TOPVME sheet ay nagpapatunay lamang ng RS232 104U/Pulse mode at mga DIP setting; hindi ito kumpletong byte protocol. Ang firmware 9600 8E1 at ilang command/event bytes ay batay sa hiwalay na ICT 104U reference, hindi pa kinumpirma ng TOPVME para sa eksaktong TB74 revision. Bench-test muna ang handshake, bill code, accept/reject/stack outcome, transceiver/harness, voltage at inhibit wiring bago tumanggap ng pera. Tingnan ang [`docs/TB74_104U_RESEARCH.md`](docs/TB74_104U_RESEARCH.md).
7. Generic `BILL:<minor-unit>` ASCII mode ay test frame lang, hindi universal RS-232 protocol. Thermal printer ay basic ESC/POS; subukan ang baud/paper/cutter.

## E. Captive portal coin-to-voucher flow

1. Kailangang naka-login ang Android admin app, naka-online ang RouterOS, at aktibo ang Bluetooth SPP connection sa ESP32. Panatilihing gising/active ang app; ito ang tulay mula portal/backend papuntang Bluetooth, dahil hindi direktang makakagamit ng ESP32 SPP ang captive webpage.
2. Pindutin ng customer ang **Start coin purchase** sa portal. Gumagawa ang backend ng kiosk transaction; Android bridge ang kumukuha nito at nagpapadala ng session ID sa ESP32. Tinatalaga ang susunod na coin/bill event sa session na iyon.
3. Ipo-poll ng portal ang session status. Kapag naabot ang voucher plan at matagumpay ang MikroTik sync, ipapakita ang one-time-use voucher code. Kapag kulang ang bayad, makikita ang waiting/credit state. May session timeout; subukan ang disconnect, app sleep, RouterOS offline at retry cases.
4. Kung wala ang Android bridge, maaari pa ring mag-validate/login gamit ang umiiral nang voucher code, pero hindi makakolekta ng bagong coin transaction ang portal. Ang Android polling/rebind ay tumutulong sa reconnect; hindi ito kapalit ng permanenteng unattended controller.
5. Maglaan ng refund/timeout at manual reconciliation procedure. Huwag tumanggap ng live cash hangga't hindi nasusubukan ang full flow sa test hardware.

## F. Automated bayad-to-voucher at online/offline behavior

1. Sa app, i-test ang RouterOS connection at tiyaking `ONLINE`; gumawa ng voucher plan na tumutugma sa RouterOS profile at halaga sa minor units.
2. Ang ESP32 outbox ay hanggang 8 unacknowledged events; Android phone ay mayroon ding local retry queue. Unique event IDs ang pang-iwas sa duplicate credit. Idle-based 120-second session boundary ay heuristic lamang.
3. Kapag offline ang RouterOS bago maitala ang payment, backend ay tumatanggi at nananatili ang event sa retry queue; software gate ay maaaring magsara kapag natukoy ang offline. **Hindi nito pisikal na mapipigilan** ang acceptor kung walang tama at nasubok na wired inhibit output.
4. Kapag pending ang RouterOS provisioning pagkatapos mairecord ang event, gamitin ang Test/Sync. Hindi dapat ipakita bilang ready-to-use ang voucher code hangga't hindi synced ang RouterOS account.
5. Sales analytics ay nasa Dashboard; RouterOS logs ay nasa Vouchers tab. Itugma ang recorded minor units sa aktuwal na cash count.

## Mahahalagang limitasyon at test status

- Walang claim na zero bugs o production certification. Sa kasalukuyang environment, walang Flutter/Dart/Android SDK, PlatformIO/Arduino CLI, pisikal na ESP32, RouterOS o bill/coin acceptor kaya hindi pa na-build o nasubukan ang native app/firmware at hardware integration.
- RS-232 protocol/harness at inhibit polarity ay dapat kumpirmahin sa eksaktong TOP TB74 revision. Huwag magpalagay na ICT command bytes ay garantisadong katugma.
- HTTP sa LAN ay para lamang sa isolated test network; gumamit ng HTTPS, segmentation, backups at monitored admin access sa production.
- Mag-test ng queue limits, power loss, reconnect, RouterOS sync error, app background suspension, invalid/disabled code, expired portal session at printer failure bago mag-live.


**Limitasyon sa sobrang bayad:** sa kasalukuyang flow, isang voucher lamang ang iniisyu sa bawat threshold crossing. Kung lumampas ang bill/coin total sa presyo ng plan, maiiwan ang sobrang halaga bilang backend credit; wala pang automatic na sukli o multi-voucher issuance sa portal. Itugma ang denominations at plan prices sa eksaktong bayad, o magtakda ng malinaw na operator refund/reconciliation bago tumanggap ng cash.
