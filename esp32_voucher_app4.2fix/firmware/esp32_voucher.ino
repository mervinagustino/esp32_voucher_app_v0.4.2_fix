/*
 * ESP32 original / DevKit 38-pin; Bluetooth Classic SPP + coin/bill pulse counters + UART printer/acceptor.
 * IMPORTANT: isolate coin/bill logic outputs. RS-232 +/- voltage MUST pass through MAX3232; never direct to GPIO/UART.
 * UART decoder is generic ASCII-line mode, NOT a vendor-specific binary protocol. Adapt it to the exact acceptor manual.
 */
#include <BluetoothSerial.h>
#include <ArduinoJson.h>   // ArduinoJson 7
#include <Preferences.h>
#include <esp_system.h>
#include <HardwareSerial.h>

#if !defined(CONFIG_BT_ENABLED) || !defined(CONFIG_BLUEDROID_ENABLED) || !defined(CONFIG_BT_SPP_ENABLED)
#error "Select a Bluetooth Classic capable original ESP32 target, not ESP32-C3/S3."
#endif

BluetoothSerial SerialBT;
HardwareSerial Printer(1);
HardwareSerial BillPort(2);
Preferences prefs;
static const char* DEVICE_NAME="ESP32-Voucher";
static const int COIN_PIN=27, BILL_PULSE_PIN=26;
static const int PRINTER_RX=33, PRINTER_TX=25, BILL_RX=16, BILL_TX=17;
// Set these only after checking the acceptor manual and using an isolated transistor/optocoupler.
// -1 disables physical inhibit wiring; then the app/backend gate is logical only.
#define COIN_INHIBIT_PIN -1
#define COIN_INHIBIT_ACTIVE_LEVEL LOW
#define BILL_INHIBIT_PIN -1
#define BILL_INHIBIT_ACTIVE_LEVEL LOW
static const uint32_t PRINTER_BAUD=9600;
static const uint32_t PULSE_DEBOUNCE_US=8000;
static const uint32_t BURST_GAP_MS=250;
static const uint8_t MAP_MAX=8;

typedef struct { uint16_t pulses; uint32_t value; } PulseRate;
PulseRate coinMap[MAP_MAX], billMap[MAP_MAX];
uint8_t coinMapN=0, billMapN=0;
volatile uint32_t coinPulseTotal=0, billPulseTotal=0;
volatile uint32_t coinLastUs=0, billLastUs=0;
uint32_t coinHandled=0, billHandled=0;
bool coinEnabled=true, billEnabled=true, printerEnabled=true, paymentsEnabled=false;
bool billAsciiMode=true, bill104uMode=false, bill104uReady=false, billExpectCode=false, diagnosticRaw=false;
uint32_t billBaud=9600;
uint32_t tb74AmountMinor[5]={0,0,0,0,0};uint32_t lastTb74PollMs=0;
String sppLine, billLine, deviceTag;
uint32_t eventSequence=0, lastOutboxFlushMs=0, lastPaymentEventMs=0, sessionSequence=0;
static const uint32_t SESSION_IDLE_TIMEOUT_MS=120000;
String purchaseSessionId;bool portalSessionActive=false;
String paymentOutbox[8]; uint8_t paymentOutboxCount=0;
bool calibrating=false;
char calibrationDevice[12]="";
uint32_t calibrationStartCount=0, calibrationLastSent=0;

void IRAM_ATTR coinISR(){uint32_t now=micros(); if((uint32_t)(now-coinLastUs)>=PULSE_DEBOUNCE_US){coinPulseTotal++;coinLastUs=now;}}
void IRAM_ATTR billPulseISR(){uint32_t now=micros(); if((uint32_t)(now-billLastUs)>=PULSE_DEBOUNCE_US){billPulseTotal++;billLastUs=now;}}
void emitDoc(JsonDocument& d){serializeJson(d,SerialBT);SerialBT.write('\n');}
void ack(const char* type,bool ok,const char* msg);
void saveOutbox(){JsonDocument q;JsonArray arr=q.to<JsonArray>();for(uint8_t i=0;i<paymentOutboxCount;i++)arr.add(paymentOutbox[i]);String raw;serializeJson(q,raw);prefs.putString("payment_q",raw);}
bool queuePayment(JsonDocument& d){if(paymentOutboxCount>=8){ack("payment.queue.full",false,"ESP32 outbox full; stop accepting payment until sync recovers");return false;}String raw;serializeJson(d,raw);paymentOutbox[paymentOutboxCount++]=raw;saveOutbox();if(SerialBT.hasClient()){SerialBT.print(raw);SerialBT.write('\n');}return true;}
void flushPaymentOutbox(){if(!SerialBT.hasClient()||(uint32_t)(millis()-lastOutboxFlushMs)<2000)return;lastOutboxFlushMs=millis();for(uint8_t i=0;i<paymentOutboxCount;i++){SerialBT.print(paymentOutbox[i]);SerialBT.write('\n');}}
void acknowledgePayment(const char* id){if(!id||!*id)return;for(uint8_t i=0;i<paymentOutboxCount;i++){JsonDocument d;if(!deserializeJson(d,paymentOutbox[i])&&String(d["eventId"]|"")==id){for(uint8_t j=i+1;j<paymentOutboxCount;j++)paymentOutbox[j-1]=paymentOutbox[j];paymentOutboxCount--;saveOutbox();JsonDocument r;r["type"]="payment.acknowledged";r["eventId"]=id;emitDoc(r);return;}}}
void applyInhibits(){if(COIN_INHIBIT_PIN>=0)digitalWrite(COIN_INHIBIT_PIN,(paymentsEnabled&&coinEnabled)?!COIN_INHIBIT_ACTIVE_LEVEL:COIN_INHIBIT_ACTIVE_LEVEL);if(BILL_INHIBIT_PIN>=0)digitalWrite(BILL_INHIBIT_PIN,(paymentsEnabled&&billEnabled)?!BILL_INHIBIT_ACTIVE_LEVEL:BILL_INHIBIT_ACTIVE_LEVEL);}
void ack(const char* type,bool ok,const char* msg=""){JsonDocument d;d["type"]=type;d["ok"]=ok;if(*msg)d["message"]=msg;emitDoc(d);}
void saveMap(const char* key,PulseRate* map,uint8_t n){String s;for(uint8_t i=0;i<n;i++){if(i)s+=';';s+=String(map[i].pulses);s+=',';s+=String(map[i].value);}prefs.putString(key,s);}
void loadMap(const char* key,PulseRate* map,uint8_t& n){n=0;String s=prefs.getString(key,"");int pos=0;while(pos<s.length()&&n<MAP_MAX){int end=s.indexOf(';',pos);if(end<0)end=s.length();String pair=s.substring(pos,end);int comma=pair.indexOf(',');if(comma>0){uint32_t p=pair.substring(0,comma).toInt(),v=pair.substring(comma+1).toInt();if(p>0&&p<=65535&&v>0){map[n++]={(uint16_t)p,v};}}pos=end+1;}}
void putRate(PulseRate* map,uint8_t& n,const char* key,uint32_t pulses,uint32_t value){if(!pulses||pulses>65535||!value)return;for(uint8_t i=0;i<n;i++)if(map[i].pulses==pulses){map[i].value=value;saveMap(key,map,n);return;}if(n<MAP_MAX)map[n++]={(uint16_t)pulses,value};else{ack("calibration.result",false,"Mapping capacity full; clear a map first");return;}saveMap(key,map,n);}
int32_t lookupValue(PulseRate* map,uint8_t n,uint32_t p){for(uint8_t i=0;i<n;i++)if(map[i].pulses==p)return (int32_t)map[i].value;return -1;}
String nextEventId(){return deviceTag+"-"+String(++eventSequence);}
String activeSessionId(){uint32_t now=millis();if(!portalSessionActive&&(purchaseSessionId.length()==0||(uint32_t)(now-lastPaymentEventMs)>SESSION_IDLE_TIMEOUT_MS)){purchaseSessionId=deviceTag+"-S"+String(++sessionSequence)+"-"+String((uint32_t)esp_random(),HEX);}lastPaymentEventMs=now;return purchaseSessionId;}
void pulseEvent(const char* device,uint32_t pulses){int32_t value=!strcmp(device,"coinslot")?lookupValue(coinMap,coinMapN,pulses):lookupValue(billMap,billMapN,pulses);JsonDocument d;if(value>=0){d["type"]=!strcmp(device,"coinslot")?"coin.accepted":"bill.accepted";d["amountMinor"]=value;}else{d["type"]="calibration.unmapped";d["device"]=device;}d["pulses"]=pulses;d["unit"]="minor_currency_unit";if(value>=0){d["eventId"]=nextEventId();d["deviceId"]=deviceTag;d["sessionId"]=activeSessionId();d["source"]=!strcmp(device,"coinslot")?"coin":"bill";queuePayment(d);}else emitDoc(d);}
void printTest(){if(!printerEnabled){ack("printer.test.result",false,"Printer disabled");return;}const uint8_t init[]={0x1B,0x40};Printer.write(init,sizeof(init));Printer.println("ESP32 VOUCHER PRINTER");Printer.println("SPP / UART OK");const uint8_t feed[]={0x0A,0x0A,0x1D,0x56,0x00};Printer.write(feed,sizeof(feed));ack("printer.test.result",true,"Test bytes sent");}
void status(){uint32_t cSnap,bSnap;noInterrupts();cSnap=coinPulseTotal;bSnap=billPulseTotal;interrupts();JsonDocument d;d["type"]="status";d["deviceId"]=DEVICE_NAME;d["coinEnabled"]=coinEnabled;d["billEnabled"]=billEnabled;d["printerEnabled"]=printerEnabled;d["paymentsEnabled"]=paymentsEnabled;d["coinPulseTotal"]=cSnap;d["billPulseTotal"]=bSnap;d["billMode"]=bill104uMode?"TB74_104U":(billAsciiMode?"ASCII_LINE":"PULSE");d["tb74Ready"]=bill104uReady;d["billBaud"]=billBaud;d["coinMapCount"]=coinMapN;d["billMapCount"]=billMapN;emitDoc(d);}
void startCalibration(const char* device){if(strcmp(device,"coinslot")&&strcmp(device,"bill_acceptor")){ack("calibration.result",false,"device must be coinslot or bill_acceptor");return;}strncpy(calibrationDevice,device,sizeof(calibrationDevice)-1);calibrating=true;noInterrupts();calibrationStartCount=!strcmp(device,"coinslot")?coinPulseTotal:billPulseTotal;if(!strcmp(device,"coinslot"))coinHandled=coinPulseTotal;else billHandled=billPulseTotal;interrupts();calibrationLastSent=0;JsonDocument d;d["type"]="calibration.started";d["device"]=device;d["startCount"]=calibrationStartCount;emitDoc(d);}
void handleCommand(const String& line){JsonDocument d;if(deserializeJson(d,line)){ack("error",false,"Invalid JSON");return;}const char* type=d["type"]|"";
 if(!strcmp(type,"ping")){JsonDocument r;r["type"]="pong";r["requestId"]=d["requestId"];r["deviceId"]=DEVICE_NAME;emitDoc(r);}
 else if(!strcmp(type,"status"))status();
 else if(!strcmp(type,"payment.ack")){acknowledgePayment(d["eventId"]|"");}
 else if(!strcmp(type,"payment.session.start")){const char* sid=d["sessionId"]|"";if(!*sid||strlen(sid)>128){ack("payment.session.ack",false,"Invalid sessionId");return;}purchaseSessionId=sid;portalSessionActive=true;lastPaymentEventMs=millis();JsonDocument r;r["type"]="payment.session.ack";r["sessionId"]=purchaseSessionId;r["ok"]=true;emitDoc(r);}
 else if(!strcmp(type,"payment.session.end")){portalSessionActive=false;purchaseSessionId="";ack("payment.session.ack",true,"Portal payment session ended");}
 else if(!strcmp(type,"payments.set_enabled")){paymentsEnabled=d["enabled"]|false;applyInhibits();if(bill104uMode)BillPort.write((paymentsEnabled&&billEnabled)?0x3E:0x5E);JsonDocument r;r["type"]="payments.gate.ack";r["enabled"]=paymentsEnabled;r["ok"]=true;emitDoc(r);}
 else if(!strcmp(type,"hardware.set")){const char* dev=d["device"]|"";bool en=d["enabled"]|false;if(!strcmp(dev,"coinslot"))coinEnabled=en;else if(!strcmp(dev,"bill_acceptor"))billEnabled=en;else if(!strcmp(dev,"printer"))printerEnabled=en;else{ack("hardware.ack",false,"Unknown device");return;}applyInhibits();if(bill104uMode&&!strcmp(dev,"bill_acceptor"))BillPort.write((en&&paymentsEnabled)?0x3E:0x5E);JsonDocument r;r["type"]="hardware.ack";r["device"]=dev;r["enabled"]=en;r["ok"]=true;emitDoc(r);}
 else if(!strcmp(type,"calibration.start")){startCalibration(d["device"]|"");}
 else if(!strcmp(type,"calibration.finish")){if(!calibrating){ack("calibration.result",false,"No active calibration");return;}uint32_t total;noInterrupts();total=!strcmp(calibrationDevice,"coinslot")?coinPulseTotal:billPulseTotal;interrupts();uint32_t n=total-calibrationStartCount;if(!strcmp(calibrationDevice,"coinslot"))coinHandled=total;else billHandled=total;JsonDocument r;r["type"]="calibration.result";r["device"]=calibrationDevice;r["pulses"]=n;r["unit"]="pulses per accepted item";r["ok"]=n>0;emitDoc(r);calibrating=false;}
 else if(!strcmp(type,"calibration.set")){const char* dev=d["device"]|"";uint32_t pulses=d["pulses"]|0;uint32_t amount=d["amountMinor"]|0;if(!strcmp(dev,"coinslot"))putRate(coinMap,coinMapN,"coin_map",pulses,amount);else if(!strcmp(dev,"bill_acceptor"))putRate(billMap,billMapN,"bill_map",pulses,amount);else{ack("calibration.result",false,"Invalid device");return;}JsonDocument r;r["type"]="calibration.saved";r["device"]=dev;r["pulses"]=pulses;r["amountMinor"]=amount;r["ok"]=true;emitDoc(r);}
 else if(!strcmp(type,"bill.protocol.set")){const char* mode=d["mode"]|"ASCII_LINE";if(!strcmp(mode,"PULSE")){billAsciiMode=false;bill104uMode=false;prefs.putBool("bill_ascii",false);prefs.putBool("bill_104u",false);}else if(!strcmp(mode,"ASCII_LINE")){billAsciiMode=true;bill104uMode=false;prefs.putBool("bill_ascii",true);prefs.putBool("bill_104u",false);}else if(!strcmp(mode,"TB74_104U")){billAsciiMode=false;bill104uMode=true;prefs.putBool("bill_ascii",false);prefs.putBool("bill_104u",true);}else{ack("bill.protocol.ack",false,"Supported modes: ASCII_LINE, PULSE, TB74_104U");return;}uint32_t baud=d["baud"]|9600;if(baud<1200||baud>115200){ack("bill.protocol.ack",false,"Invalid baud");return;}billBaud=baud;prefs.putUInt("bill_baud",billBaud);BillPort.end();BillPort.begin(billBaud,bill104uMode?SERIAL_8E1:SERIAL_8N1,BILL_RX,BILL_TX);bill104uReady=false;if(bill104uMode)BillPort.write((paymentsEnabled&&billEnabled)?0x3E:0x5E);JsonDocument r;r["type"]="bill.protocol.ack";r["mode"]=mode;r["baud"]=billBaud;r["parity"]=bill104uMode?"8E1":"8N1";r["ok"]=true;emitDoc(r);}
 else if(!strcmp(type,"bill.tb74.map")){uint8_t index=d["index"]|255;uint32_t amount=d["amountMinor"]|0;if(index>4){ack("bill.tb74.map.ack",false,"index must be 0..4");return;}tb74AmountMinor[index]=amount;String key="tb74_"+String(index);prefs.putUInt(key.c_str(),amount);JsonDocument r;r["type"]="bill.tb74.map.ack";r["index"]=index;r["billCode"]=0x40+index;r["amountMinor"]=amount;r["ok"]=true;emitDoc(r);}
 else if(!strcmp(type,"bill.tb74.reset")){if(!bill104uMode){ack("bill.tb74.ack",false,"Select TB74_104U mode first");return;}BillPort.write(0x30);bill104uReady=false;ack("bill.tb74.ack",true,"Reset command sent; waiting for 104U power-up handshake");}
 else if(!strcmp(type,"bill.tb74.poll")){if(!bill104uMode){ack("bill.tb74.ack",false,"Select TB74_104U mode first");return;}BillPort.write(0x0C);ack("bill.tb74.ack",true,"Status poll sent");}
 else if(!strcmp(type,"bill.diagnostic.set")){diagnosticRaw=d["enabled"]|false;prefs.putBool("bill_diag",diagnosticRaw);ack("bill.diagnostic.ack",true,"Raw UART hex diagnostics updated");}
 else if(!strcmp(type,"printer.test"))printTest();
 else if(!strcmp(type,"voucher.receipt")){if(!printerEnabled){ack("voucher.receipt.result",false,"Printer disabled");return;}const uint8_t init[]={0x1B,0x40};Printer.write(init,sizeof(init));Printer.println("WI-FI VOUCHER");Printer.println("------------------------");Printer.print("User: ");Printer.println((const char*)(d["username"]|""));Printer.print("Pass: ");Printer.println((const char*)(d["password"]|""));Printer.print("Profile: ");Printer.println((const char*)(d["profile"]|""));Printer.println("Keep this receipt safe.");const uint8_t feed[]={0x0A,0x0A,0x1D,0x56,0x00};Printer.write(feed,sizeof(feed));ack("voucher.receipt.result",true,"Voucher receipt printed");}
 else if(!strcmp(type,"config.get")){JsonDocument r;r["type"]="config";r["coinPin"]=COIN_PIN;r["billPulsePin"]=BILL_PULSE_PIN;r["printerRx"]=PRINTER_RX;r["printerTx"]=PRINTER_TX;r["billRx"]=BILL_RX;r["billTx"]=BILL_TX;r["coinInhibitPin"]=COIN_INHIBIT_PIN;r["billInhibitPin"]=BILL_INHIBIT_PIN;r["coinDebounceUs"]=PULSE_DEBOUNCE_US;r["burstGapMs"]=BURST_GAP_MS;emitDoc(r);}
 else if(!strcmp(type,"voucher.enable")||!strcmp(type,"voucher.disable")||!strcmp(type,"voucher.created")){JsonDocument r;r["type"]="voucher.ack";r["ok"]=true;r["action"]=type;r["username"]=d["username"];emitDoc(r);}
 else ack("error",false,"Unsupported command");
}
void processPulseInput(){uint32_t c,b,cu,bu;noInterrupts();c=coinPulseTotal;b=billPulseTotal;cu=coinLastUs;bu=billLastUs;interrupts();uint32_t nowUs=micros();
 if(calibrating){uint32_t total=!strcmp(calibrationDevice,"coinslot")?c:b;uint32_t count=total-calibrationStartCount;if(count!=calibrationLastSent){calibrationLastSent=count;JsonDocument d;d["type"]="calibration.progress";d["device"]=calibrationDevice;d["pulses"]=count;emitDoc(d);}return;}
 if(coinEnabled&&c!=coinHandled&&(uint32_t)(nowUs-cu)>=BURST_GAP_MS*1000UL){uint32_t n=c-coinHandled;coinHandled=c;pulseEvent("coinslot",n);}else if(!coinEnabled)coinHandled=c;
 if(!billAsciiMode&&!bill104uMode&&billEnabled&&b!=billHandled&&(uint32_t)(nowUs-bu)>=BURST_GAP_MS*1000UL){uint32_t n=b-billHandled;billHandled=b;pulseEvent("bill_acceptor",n);}else if(!billEnabled)billHandled=b;
}
void processBillUart(){
 if(bill104uMode){
  while(BillPort.available()){
   uint8_t ch=(uint8_t)BillPort.read();
   if(diagnosticRaw){JsonDocument raw;raw["type"]="bill.raw";char hex[3];snprintf(hex,sizeof(hex),"%02X",ch);raw["hex"]=hex;emitDoc(raw);}
   if(ch==0x80||ch==0x8F){BillPort.write(0x02);bill104uReady=true;JsonDocument r;r["type"]="bill.tb74.ready";r["ready"]=true;emitDoc(r);continue;}
   if(ch==0x81){billExpectCode=true;continue;}
   if(billExpectCode&&!(ch>=0x40&&ch<=0x44)){billExpectCode=false;}
   if(billExpectCode&&ch>=0x40&&ch<=0x44){billExpectCode=false;uint8_t index=ch-0x40;uint32_t amount=tb74AmountMinor[index];if(!paymentsEnabled||!billEnabled||!bill104uReady||amount==0){BillPort.write(0x0F);JsonDocument r;r["type"]="bill.tb74.rejected";r["billCode"]=ch;r["reason"]=amount==0?"unmapped denomination":"payment gate disabled or validator not ready";emitDoc(r);continue;}JsonDocument d;d["type"]="bill.accepted";d["amountMinor"]=amount;d["billCode"]=ch;d["protocol"]="TB74_104U";d["eventId"]=nextEventId();d["deviceId"]=deviceTag;d["sessionId"]=activeSessionId();d["source"]="bill";if(queuePayment(d)){BillPort.write(0x02);JsonDocument r;r["type"]="bill.tb74.accepting";r["billCode"]=ch;r["amountMinor"]=amount;emitDoc(r);}else BillPort.write(0x0F);continue;}
   if(ch==0x10||ch==0x11){JsonDocument r;r["type"]="bill.tb74.stack.result";r["stacked"]=ch==0x10;r["raw"]=ch;emitDoc(r);continue;}
   if(ch==0x20||ch==0x21||ch==0x22||ch==0x23||ch==0x24||ch==0x25||ch==0x27||ch==0x28||ch==0x29||ch==0x2A||ch==0x2E||ch==0x2F){JsonDocument r;r["type"]="bill.tb74.status";r["raw"]=ch;r["message"]="TB74/104U status or error response; consult exact TB74 manual for code meaning";emitDoc(r);continue;}
   if(ch==0x3E){bill104uReady=true;continue;}if(ch==0x5E){bill104uReady=false;continue;}
  }
  if(bill104uMode&&bill104uReady&&(uint32_t)(millis()-lastTb74PollMs)>2000){BillPort.write(0x0C);lastTb74PollMs=millis();}
  return;
 }
 while(BillPort.available()){uint8_t ch=(uint8_t)BillPort.read();if(diagnosticRaw){JsonDocument d;d["type"]="bill.raw";char hex[3];snprintf(hex,sizeof(hex),"%02X",ch);d["hex"]=hex;emitDoc(d);}if(!billAsciiMode)continue;if(ch=='\n'||ch=='\r'){billLine.trim();if(billEnabled&&billLine.startsWith("BILL:")){String number=billLine.substring(5);char* end=nullptr;long amount=strtol(number.c_str(),&end,10);if(end!=number.c_str()&&*end=='\0'&&amount>0){JsonDocument d;d["type"]="bill.accepted";d["amountMinor"]=amount;d["protocol"]="ASCII_LINE";d["eventId"]=nextEventId();d["deviceId"]=deviceTag;d["sessionId"]=activeSessionId();d["source"]="bill";queuePayment(d);}else ack("bill.parse.error",false,"Expected BILL:<positive integer>");}billLine="";}else if(ch>=32&&ch<=126&&billLine.length()<80)billLine+=(char)ch;else if(billLine.length()>=80)billLine="";}
}
void setup(){Serial.begin(115200);prefs.begin("voucher",false);String queued=prefs.getString("payment_q","[]");JsonDocument q;if(!deserializeJson(q,queued)){for(JsonVariant v:q.as<JsonArray>()){if(paymentOutboxCount<8)paymentOutbox[paymentOutboxCount++]=v.as<String>();}}loadMap("coin_map",coinMap,coinMapN);loadMap("bill_map",billMap,billMapN);billAsciiMode=prefs.getBool("bill_ascii",true);bill104uMode=prefs.getBool("bill_104u",false);billBaud=prefs.getUInt("bill_baud",9600);for(uint8_t i=0;i<5;i++){String key="tb74_"+String(i);tb74AmountMinor[i]=prefs.getUInt(key.c_str(),0);}diagnosticRaw=prefs.getBool("bill_diag",false);pinMode(COIN_PIN,INPUT_PULLUP);pinMode(BILL_PULSE_PIN,INPUT_PULLUP);if(COIN_INHIBIT_PIN>=0){pinMode(COIN_INHIBIT_PIN,OUTPUT);}if(BILL_INHIBIT_PIN>=0){pinMode(BILL_INHIBIT_PIN,OUTPUT);}applyInhibits();attachInterrupt(digitalPinToInterrupt(COIN_PIN),coinISR,FALLING);attachInterrupt(digitalPinToInterrupt(BILL_PULSE_PIN),billPulseISR,FALLING);Printer.begin(PRINTER_BAUD,SERIAL_8N1,PRINTER_RX,PRINTER_TX);BillPort.begin(billBaud,bill104uMode?SERIAL_8E1:SERIAL_8N1,BILL_RX,BILL_TX);SerialBT.begin(DEVICE_NAME);deviceTag=String(DEVICE_NAME)+"-"+String((uint32_t)esp_random(),HEX);Serial.println("SPP ready; coin GPIO27, bill pulse GPIO26, TB74 104U optional on UART2 via MAX3232");}
void loop(){while(SerialBT.available()){char ch=(char)SerialBT.read();if(ch=='\n'){sppLine.trim();if(sppLine.length())handleCommand(sppLine);sppLine="";}else if(ch!='\r'&&sppLine.length()<1024)sppLine+=ch;else if(sppLine.length()>=1024)sppLine="";}if(!SerialBT.hasClient()&&paymentsEnabled){paymentsEnabled=false;applyInhibits();}processBillUart();processPulseInput();flushPaymentOutbox();delay(2);}
