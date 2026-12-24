import 'dart:convert';
import 'package:shared_preferences/shared_preferences.dart';

class PaymentQueue {
  static const _key='voucher_pending_payment_events_v1';
  Future<List<Map<String,dynamic>>> read() async {
    final prefs=await SharedPreferences.getInstance();
    return (prefs.getStringList(_key)??[]).map((s)=>Map<String,dynamic>.from(jsonDecode(s) as Map)).toList();
  }
  Future<bool> add(Map<String,dynamic> event) async {
    final prefs=await SharedPreferences.getInstance();
    final items=prefs.getStringList(_key)??[];
    final id='${event['eventId']}';
    if(items.any((s){try{return jsonDecode(s)['eventId']==id;}catch(_){return false;}}))return true;
    items.add(jsonEncode(event));
    // Do not silently discard previously accepted payment events. Fail loudly at a hard safety cap.
    if(items.length>=5000)return false;
    await prefs.setStringList(_key,items);
    return true;
  }
  Future<void> remove(String eventId) async {
    final prefs=await SharedPreferences.getInstance();
    final items=prefs.getStringList(_key)??[];
    items.removeWhere((s){try{return jsonDecode(s)['eventId']==eventId;}catch(_){return true;}});
    await prefs.setStringList(_key,items);
  }
  Future<int> count() async => (await read()).length;
}
