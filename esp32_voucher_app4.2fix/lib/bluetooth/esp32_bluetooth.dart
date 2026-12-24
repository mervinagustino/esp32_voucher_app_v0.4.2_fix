import 'dart:async';
import 'package:flutter/services.dart';

/// Bluetooth Classic SPP bridge implemented natively with Android BluetoothSocket.
/// ESP32 must advertise/accept RFCOMM using the standard SPP UUID.
class Esp32Bluetooth {
  Esp32Bluetooth._();
  static final Esp32Bluetooth instance = Esp32Bluetooth._();

  static const _methods = MethodChannel('com.example.esp32voucher/bluetooth');
  static const _events = EventChannel('com.example.esp32voucher/bluetooth_events');

  Stream<Map<String, dynamic>> get events => _events.receiveBroadcastStream().map(
        (value) => Map<String, dynamic>.from(value as Map),
      );

  Future<List<Map<String, dynamic>>> bondedDevices() async {
    final result = await _methods.invokeListMethod<dynamic>('getBondedDevices');
    return (result ?? const []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
  }

  Future<void> connect(String macAddress) =>
      _methods.invokeMethod<void>('connect', {'address': macAddress});

  /// Send one JSON command per line. Native side appends LF if absent.
  Future<void> sendJson(Map<String, dynamic> message) =>
      _methods.invokeMethod<void>('send', {'data': message});

  Future<void> disconnect() => _methods.invokeMethod<void>('disconnect');
}
