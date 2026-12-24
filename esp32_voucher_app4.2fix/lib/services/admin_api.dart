import 'dart:convert';
import 'package:http/http.dart' as http;

class AdminApi {
  AdminApi(this.baseUrl);
  final String baseUrl;
  String? token;
  Map<String, String> get _headers => {'Content-Type': 'application/json', if (token != null) 'Authorization': 'Bearer $token'};
  Uri _uri(String path) => Uri.parse('${baseUrl.replaceFirst(RegExp(r'/$'), '')}$path');
  Future<dynamic> _request(String method, String path, [Object? body]) async {
    final req = http.Request(method, _uri(path))..headers.addAll(_headers);
    if (body != null) req.body = jsonEncode(body);
    final streamed = await req.send().timeout(const Duration(seconds: 15));
    final text = await streamed.stream.bytesToString();
    final data = text.isEmpty ? null : jsonDecode(text);
    if (streamed.statusCode < 200 || streamed.statusCode >= 300) {
      throw Exception(data is Map ? (data['detail'] ?? 'HTTP ${streamed.statusCode}') : 'HTTP ${streamed.statusCode}');
    }
    return data;
  }
  Future<Map<String,dynamic>> login(String username,String password) async { final r=Map<String,dynamic>.from(await _request('POST','/auth/login',{'username':username,'password':password})); token=r['access_token'] as String; return r; }
  Future<void> changeAccount(String currentPassword,String newUsername,String newPassword) async { await _request('POST','/auth/account',{'current_password':currentPassword,'new_username':newUsername,'new_password':newPassword}); token=null; }
  Future<Map<String,dynamic>> dashboard() async => Map<String,dynamic>.from(await _request('GET','/api/dashboard'));
  Future<List<Map<String,dynamic>>> vouchers() async => (await _request('GET','/api/vouchers') as List).map((e)=>Map<String,dynamic>.from(e)).toList();
  Future<Map<String,dynamic>> createVoucher({String? profile,String? username,String? password,String? ip}) async => Map<String,dynamic>.from(await _request('POST','/api/vouchers',{'profile':profile??'default','username':username,'password':password,'ip_address':ip}));
  Future<Map<String,dynamic>> toggleVoucher(String username,bool enabled) async => Map<String,dynamic>.from(await _request('PUT','/api/vouchers/$username/enabled',{'enabled':enabled}));
  Future<Map<String,dynamic>> hardware() async => Map<String,dynamic>.from(await _request('GET','/api/hardware'));
  Future<void> toggleHardware(String name,bool enabled) async { await _request('PUT','/api/hardware/$name/enabled',{'enabled':enabled}); }
  Future<void> saveRouter(Map<String,dynamic> cfg) async { await _request('PUT','/api/routeros',cfg); }
  Future<Map<String,dynamic>> testRouter() async => Map<String,dynamic>.from(await _request('POST','/api/routeros/test',{}));
  Future<Map<String,dynamic>> routerLogs() async => Map<String,dynamic>.from(await _request('GET','/api/routeros/logs?limit=100'));
  Future<Map<String,dynamic>> syncPending() async => Map<String,dynamic>.from(await _request('POST','/api/vouchers/sync-pending',{}));
  Future<List<Map<String,dynamic>>> plans() async => (await _request('GET','/api/plans') as List).map((e)=>Map<String,dynamic>.from(e)).toList();
  Future<void> savePlan(Map<String,dynamic> plan) async { await _request('POST','/api/plans',plan); }
  Future<Map<String,dynamic>> paymentEvent(Map<String,dynamic> e) async => Map<String,dynamic>.from(await _request('POST','/api/payment-events',{'event_id':e['eventId'],'device_id':e['deviceId'],'session_id':e['sessionId'],'source':e['source'],'amount_minor':e['amountMinor']}));
  Future<Map<String,dynamic>> analytics(String period) async => Map<String,dynamic>.from(await _request('GET','/api/analytics?period=$period'));
  Future<List<Map<String,dynamic>>> portalPaymentRequests() async => (await _request('GET','/api/portal/payment-requests') as List).map((e)=>Map<String,dynamic>.from(e)).toList();
  Future<void> claimPortalPayment(String sessionId) async { await _request('POST','/api/portal/payment-requests/$sessionId/claim',{}); }
}
