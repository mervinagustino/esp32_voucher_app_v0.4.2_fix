import 'package:flutter/material.dart';
import 'screens/device_screen.dart';

void main() => runApp(const VoucherApp());

class VoucherApp extends StatelessWidget {
  const VoucherApp({super.key});

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'ESP32 Voucher',
        theme: ThemeData(colorSchemeSeed: const Color(0xff126e68), useMaterial3: true),
        home: const DeviceScreen(),
      );
}
