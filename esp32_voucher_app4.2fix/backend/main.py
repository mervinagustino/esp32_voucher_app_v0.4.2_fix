from __future__ import annotations
import base64, hashlib, hmac, json, os, secrets, sqlite3, time
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
DB_PATH = Path(os.getenv('DB_PATH', str(ROOT / 'voucher.db')))
ADMIN_USER = os.getenv('ADMIN_USER', 'admin')
# Explicit demo first-run credentials; change immediately from the app or API.
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', 'VoucherAdmin2026!')
TOKEN_KEY = os.getenv('TOKEN_KEY', '')
TOKEN_TTL = int(os.getenv('TOKEN_TTL_SECONDS', '43200'))
try: LOCAL_TZ=ZoneInfo(os.getenv('APP_TIMEZONE','Asia/Manila'))
except ZoneInfoNotFoundError: LOCAL_TZ=timezone.utc
app = FastAPI(title='ESP32 Voucher Controller API', version='0.4.2')
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in os.getenv('CORS_ORIGINS', 'http://localhost').split(',') if x.strip()], allow_credentials=False, allow_methods=['GET','POST','PUT'], allow_headers=['Authorization','Content-Type'])

@contextmanager
def db():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally: c.close()

with db() as c:
    c.executescript('''
    CREATE TABLE IF NOT EXISTS vouchers(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, profile TEXT NOT NULL, ip_address TEXT, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, sync_state TEXT NOT NULL DEFAULT 'local', payment_id INTEGER, voucher_code TEXT);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS plans(profile TEXT PRIMARY KEY, label TEXT NOT NULL, price_minor INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, device_id TEXT NOT NULL, source TEXT NOT NULL, amount_minor INTEGER NOT NULL, state TEXT NOT NULL, voucher_username TEXT, created_at TEXT NOT NULL, detail TEXT);
    CREATE TABLE IF NOT EXISTS balances(device_id TEXT PRIMARY KEY, balance_minor INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS session_balances(session_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, balance_minor INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS portal_sessions(session_id TEXT PRIMARY KEY, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, voucher_code TEXT, detail TEXT);
    CREATE INDEX IF NOT EXISTS idx_vouchers_created ON vouchers(created_at);
    CREATE INDEX IF NOT EXISTS idx_payments_created ON payments(created_at);
    ''')
    # Migration for the earlier v0.2/v0.3 database.
    for col, decl in [('sync_state', "TEXT NOT NULL DEFAULT 'local'"), ('payment_id', 'INTEGER'), ('voucher_code', 'TEXT')]:
        try: c.execute(f'ALTER TABLE vouchers ADD COLUMN {col} {decl}')
        except sqlite3.OperationalError: pass
    alphabet='ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    for row in c.execute("SELECT username FROM vouchers WHERE voucher_code IS NULL OR voucher_code=''").fetchall():
        code=''.join(secrets.choice(alphabet) for _ in range(10))
        c.execute('UPDATE vouchers SET voucher_code=? WHERE username=?',(code,row['username']))
    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_vouchers_code ON vouchers(voucher_code)')
    if not c.execute("SELECT 1 FROM plans LIMIT 1").fetchone():
        c.execute('INSERT INTO plans(profile,label,price_minor,enabled) VALUES(?,?,?,1)', ('default','Default voucher',1000))

if not TOKEN_KEY:
    keyfile=ROOT/'.token_key'
    if keyfile.exists(): TOKEN_KEY=keyfile.read_text().strip()
    else:
        TOKEN_KEY=secrets.token_urlsafe(48); keyfile.write_text(TOKEN_KEY); keyfile.chmod(0o600)

def _hash_password(password:str,salt:bytes|None=None)->str:
    salt=salt or secrets.token_bytes(16)
    return base64.urlsafe_b64encode(salt+hashlib.pbkdf2_hmac('sha256',password.encode(),salt,240_000)).decode()
def _check_password(password:str,stored:str)->bool:
    try:
        raw=base64.urlsafe_b64decode(stored.encode()); salt,expected=raw[:16],raw[16:]
        return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256',password.encode(),salt,240_000),expected)
    except Exception:return False
with db() as c:
    if not c.execute("SELECT 1 FROM settings WHERE key='admin_hash'").fetchone():
        c.execute("INSERT INTO settings(key,value) VALUES('admin_hash',?)",(_hash_password(ADMIN_PASSWORD),))
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('admin_user',?)",(ADMIN_USER,))
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('must_change_password','true')")
    elif not c.execute("SELECT 1 FROM settings WHERE key='admin_user'").fetchone():
        c.execute("INSERT INTO settings(key,value) VALUES('admin_user',?)",(ADMIN_USER,))

def _setting(key:str,default:str='')->str:
    with db() as c: r=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
    return r['value'] if r else default

def _b64(data:bytes)->str:return base64.urlsafe_b64encode(data).decode().rstrip('=')
def _token(user:str)->str:
    head=_b64(b'{"alg":"HS256","typ":"JWT"}'); payload=_b64(json.dumps({'sub':user,'exp':int(time.time())+TOKEN_TTL}).encode()); body=f'{head}.{payload}'
    return f'{body}.{_b64(hmac.new(TOKEN_KEY.encode(),body.encode(),hashlib.sha256).digest())}'
def require_admin(authorization:str|None=Header(default=None))->str:
    if not authorization or not authorization.startswith('Bearer '):raise HTTPException(401,'Login required')
    try:
        head,payload,sig=authorization[7:].split('.'); body=f'{head}.{payload}'
        expected=_b64(hmac.new(TOKEN_KEY.encode(),body.encode(),hashlib.sha256).digest())
        claims=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))
        if not hmac.compare_digest(sig,expected) or claims['exp']<time.time():raise ValueError()
        return claims['sub']
    except Exception:raise HTTPException(401,'Invalid or expired token')

class Login(BaseModel):username:str;password:str
class AccountChange(BaseModel):current_password:str;new_username:str=Field(min_length=3,max_length=48);new_password:str=Field(min_length=12)
class VoucherCreate(BaseModel):username:str|None=None;password:str|None=None;profile:str='default';ip_address:str|None=None
class VoucherToggle(BaseModel):enabled:bool
class HardwareToggle(BaseModel):enabled:bool
class RouterConfig(BaseModel):host:str;username:str;password:str;port:int=8728;use_tls:bool=False
class PlanInput(BaseModel):profile:str=Field(min_length=1,max_length=64);label:str=Field(min_length=1,max_length=80);price_minor:int=Field(gt=0);enabled:bool=True
class PaymentEvent(BaseModel):event_id:str=Field(min_length=1,max_length=128);device_id:str=Field(min_length=1,max_length=64);session_id:str=Field(min_length=1,max_length=128);source:str;amount_minor:int=Field(gt=0,le=100000000)
class PortalCode(BaseModel):code:str=Field(min_length=6,max_length=24)

@app.get('/health')
def health():return {'ok':True,'version':app.version}
@app.post('/auth/login')
def login(d:Login):
    if not hmac.compare_digest(d.username,_setting('admin_user',ADMIN_USER)):raise HTTPException(401,'Invalid credentials')
    if not _check_password(d.password,_setting('admin_hash')):raise HTTPException(401,'Invalid credentials')
    return {'access_token':_token(d.username),'token_type':'Bearer','expires_in':TOKEN_TTL,'must_change_password':_setting('must_change_password')=='true'}
@app.post('/auth/account',dependencies=[Depends(require_admin)])
def change_account(d:AccountChange):
    if not _check_password(d.current_password,_setting('admin_hash')):raise HTTPException(401,'Current password is incorrect')
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('admin_user',?)",(d.new_username,))
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('admin_hash',?)",(_hash_password(d.new_password),))
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('must_change_password','false')")
    return {'ok':True,'username':d.new_username,'message':'Account updated; sign in again with the new credentials'}

fernet_key=base64.urlsafe_b64encode(hashlib.sha256(TOKEN_KEY.encode()).digest())
def _fernet()->Fernet:return Fernet(fernet_key)
def _router_config()->dict[str,Any]|None:
    raw=_setting('routeros')
    if not raw:return None
    if raw.startswith('enc:'):raw=_fernet().decrypt(raw[4:].encode()).decode()
    return json.loads(raw)
def _router_api():
    cfg=_router_config()
    if not cfg:raise HTTPException(503,'RouterOS is not configured')
    try:
        import routeros_api
        pool=routeros_api.RouterOsApiPool(cfg['host'],username=cfg['username'],password=cfg['password'],port=cfg['port'],use_ssl=cfg['use_tls'],plaintext_login=not cfg['use_tls'])
        return pool,pool.get_api()
    except Exception as e:raise HTTPException(502,f'RouterOS connection failed: {str(e)[:200]}')
def _router_health()->dict[str,Any]:
    try:
        pool,api=_router_api()
        try:
            identity=api.get_resource('/system/identity').get()
            resource=api.get_resource('/system/resource').get()
            return {'online':True,'identity':identity[0].get('name') if identity else 'MikroTik','version':resource[0].get('version') if resource else None,'checked_at':datetime.now(timezone.utc).isoformat()}
        finally:pool.disconnect()
    except Exception as e:return {'online':False,'error':str(e)[:250],'checked_at':datetime.now(timezone.utc).isoformat()}

def _router_add_voucher(v:dict[str,Any])->None:
    pool,api=_router_api()
    try:
        resource=api.get_resource('/ip/hotspot/user'); existing=resource.get(name=v['username'])
        attrs={'name':v['username'],'password':v['password'],'profile':v['profile'],'comment':'ESP32 auto voucher'}
        if v.get('ip_address'):attrs['address']=v['ip_address']
        if existing:resource.set(id=existing[0]['.id'],**{k:x for k,x in attrs.items() if k!='name'})
        else:resource.add(**attrs)
    finally:pool.disconnect()

def _sync_pending(username:str)->tuple[bool,str|None]:
    with db() as c:r=c.execute('SELECT * FROM vouchers WHERE username=?',(username,)).fetchone()
    if not r:return False,'Voucher record missing'
    try:
        _router_add_voucher(dict(r))
        with db() as c:
            c.execute("UPDATE vouchers SET sync_state='synced' WHERE username=?",(username,))
            c.execute("UPDATE payments SET state='completed',detail=NULL WHERE voucher_username=?",(username,))
            c.execute("UPDATE portal_sessions SET status='voucher_ready',updated_at=?,detail=NULL WHERE voucher_code=(SELECT voucher_code FROM vouchers WHERE username=?)",(datetime.now(timezone.utc).isoformat(),username))
        return True,None
    except Exception as e:
        with db() as c:
            c.execute("UPDATE vouchers SET sync_state='pending' WHERE username=?",(username,))
            c.execute("UPDATE payments SET state='pending_sync',detail=? WHERE voucher_username=?",(str(e)[:300],username))
        return False,str(e)[:300]

@app.put('/api/routeros',dependencies=[Depends(require_admin)])
def save_routeros(cfg:RouterConfig):
    encrypted='enc:'+_fernet().encrypt(cfg.model_dump_json().encode()).decode()
    with db() as c:c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('routeros',?)",(encrypted,))
    return {'ok':True,'message':'Router config saved; use Test connection to verify it'}
@app.post('/api/routeros/test',dependencies=[Depends(require_admin)])
def router_test():return _router_health()
@app.get('/api/routeros/logs',dependencies=[Depends(require_admin)])
def router_logs(limit:int=100):
    try:
        pool,api=_router_api()
        try:
            rows=api.get_resource('/log').get()
            return {'online':True,'logs':[{'time':r.get('time'),'topics':r.get('topics'),'message':r.get('message')} for r in rows[-max(1,min(limit,300)):]][::-1]}
        finally:pool.disconnect()
    except Exception as e:return {'online':False,'error':str(e)[:250],'logs':[]}

@app.get('/api/dashboard',dependencies=[Depends(require_admin)])
def dashboard():
    with db() as c:
        total=c.execute('SELECT count(*) n FROM vouchers').fetchone()['n']; enabled=c.execute('SELECT count(*) n FROM vouchers WHERE enabled=1 AND sync_state="synced"').fetchone()['n']
        pending=c.execute("SELECT count(*) n FROM vouchers WHERE sync_state='pending'").fetchone()['n']
        rev=c.execute("SELECT COALESCE(sum(amount_minor),0) n FROM payments").fetchone()['n']
        credit=c.execute('SELECT COALESCE(sum(balance_minor),0) n FROM session_balances').fetchone()['n']
    return {'total_vouchers':total,'enabled_vouchers':enabled,'pending_sync':pending,'collected_minor':rev,'unspent_credit_minor':credit,'router_configured':bool(_router_config()),'generated_at':datetime.now(timezone.utc).isoformat()}
@app.get('/api/vouchers',dependencies=[Depends(require_admin)])
def list_vouchers():
    with db() as c:rows=c.execute('SELECT * FROM vouchers ORDER BY id DESC LIMIT 500').fetchall()
    return [dict(r) for r in rows]
@app.post('/api/portal/vouchers/validate')
def portal_validate_voucher(d:PortalCode):
    code=d.code.strip().upper()
    with db() as c:r=c.execute("SELECT username,password,profile FROM vouchers WHERE voucher_code=? AND enabled=1 AND sync_state='synced'",(code,)).fetchone()
    if not r:return {'valid':False,'message':'Invalid, disabled, or not-yet-synced voucher code'}
    return {'valid':True,'username':r['username'],'password':r['password'],'profile':r['profile']}

@app.post('/api/portal/payment/start')
def portal_payment_start():
    now=datetime.now(timezone.utc);stamp=now.isoformat()
    with db() as c:
        c.execute("UPDATE portal_sessions SET status='expired',updated_at=? WHERE status IN ('waiting_bridge','collecting','credit','pending_sync') AND created_at<?",(stamp,(now-timedelta(minutes=15)).isoformat()))
        active=c.execute("SELECT session_id FROM portal_sessions WHERE status IN ('waiting_bridge','collecting','credit','pending_sync') ORDER BY created_at DESC LIMIT 1").fetchone()
        if active:raise HTTPException(409,'A coin transaction is already active at this kiosk')
        sid='P-'+secrets.token_urlsafe(18).replace('-','').replace('_','')
        c.execute("INSERT INTO portal_sessions(session_id,status,created_at,updated_at) VALUES(?,'waiting_bridge',?,?)",(sid,stamp,stamp))
    return {'session_id':sid,'status':'waiting_bridge','message':'Waiting for the kiosk Android bridge'}

@app.get('/api/portal/payment/{session_id}')
def portal_payment_status(session_id:str):
    now=datetime.now(timezone.utc);stamp=now.isoformat();cutoff=(now-timedelta(minutes=15)).isoformat()
    with db() as c:
        r=c.execute('SELECT status,created_at,updated_at,voucher_code,detail FROM portal_sessions WHERE session_id=?',(session_id,)).fetchone()
        if r and r['status'] in ('waiting_bridge','collecting','credit','pending_sync') and r['created_at']<cutoff:
            c.execute("UPDATE portal_sessions SET status='expired',updated_at=?,detail='Payment session expired' WHERE session_id=?",(stamp,session_id))
            r=c.execute('SELECT status,updated_at,voucher_code,detail FROM portal_sessions WHERE session_id=?',(session_id,)).fetchone()
    if not r:raise HTTPException(404,'Payment session not found')
    return {k:r[k] for k in ('status','updated_at','voucher_code','detail')}

@app.get('/api/portal/payment-requests',dependencies=[Depends(require_admin)])
def portal_payment_requests():
    stale=(datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()
    with db() as c:rows=c.execute("SELECT session_id,status FROM portal_sessions WHERE status='waiting_bridge' OR (status IN ('collecting','credit','pending_sync') AND updated_at<?) ORDER BY created_at LIMIT 10",(stale,)).fetchall()
    return [dict(r) for r in rows]

@app.post('/api/portal/payment-requests/{session_id}/claim',dependencies=[Depends(require_admin)])
def claim_portal_payment(session_id:str):
    now=datetime.now(timezone.utc).isoformat();stale=(datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()
    with db() as c:
        row=c.execute('SELECT status,updated_at FROM portal_sessions WHERE session_id=?',(session_id,)).fetchone()
        if not row:raise HTTPException(404,'Payment request not found or expired')
        if row['status']=='waiting_bridge':
            cur=c.execute("UPDATE portal_sessions SET status='collecting',updated_at=? WHERE session_id=? AND status='waiting_bridge'",(now,session_id));status='collecting'
        elif row['status'] in ('collecting','credit','pending_sync') and row['updated_at']<stale:
            cur=c.execute('UPDATE portal_sessions SET updated_at=? WHERE session_id=? AND status=? AND updated_at=?',(now,session_id,row['status'],row['updated_at']));status=row['status']
        else:raise HTTPException(409,'Payment request is already bound or expired')
    if not cur.rowcount:raise HTTPException(409,'Payment request was claimed by another bridge')
    return {'ok':True,'session_id':session_id,'status':status}

@app.post('/api/vouchers',dependencies=[Depends(require_admin)])
def create_voucher(d:VoucherCreate):
    username=d.username or secrets.token_urlsafe(6).replace('-','').replace('_','')[:9]; password=d.password or secrets.token_urlsafe(8)[:12]; code=''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(10))
    try:
        with db() as c:c.execute("INSERT INTO vouchers(username,password,profile,ip_address,enabled,created_at,sync_state,voucher_code) VALUES(?,?,?,?,1,?,'pending',?)",(username,password,d.profile,d.ip_address,datetime.now(timezone.utc).isoformat(),code))
    except sqlite3.IntegrityError:raise HTTPException(409,'Voucher username already exists')
    synced,error=_sync_pending(username)
    return {'username':username,'password':password if synced else None,'voucher_code':code if synced else None,'profile':d.profile,'ip_address':d.ip_address,'enabled':True,'sync_state':'synced' if synced else 'pending','router_synced':synced,'sync_error':error}
@app.put('/api/vouchers/{username}/enabled',dependencies=[Depends(require_admin)])
def set_voucher_enabled(username:str,state:VoucherToggle):
    with db() as c:cur=c.execute('UPDATE vouchers SET enabled=? WHERE username=?',(int(state.enabled),username))
    if not cur.rowcount:raise HTTPException(404,'Voucher not found')
    synced=False;error=None
    try:
        pool,api=_router_api()
        try:
            res=api.get_resource('/ip/hotspot/user');rows=res.get(name=username)
            if not rows:raise RuntimeError('Voucher missing on RouterOS')
            res.set(id=rows[0]['.id'],disabled='no' if state.enabled else 'yes');synced=True
        finally:pool.disconnect()
    except Exception as e:error=str(e)[:250]
    return {'username':username,'enabled':state.enabled,'router_synced':synced,'sync_error':error}
@app.post('/api/vouchers/sync-pending',dependencies=[Depends(require_admin)])
def sync_pending():
    with db() as c:rows=c.execute("SELECT username FROM vouchers WHERE sync_state='pending'").fetchall()
    results=[]
    for r in rows:
        ok,error=_sync_pending(r['username'])
        item={'username':r['username'],'synced':ok,'error':error}
        if ok:
            with db() as c:v=c.execute('SELECT username,password,profile,voucher_code FROM vouchers WHERE username=?',(r['username'],)).fetchone()
            item['voucher']=dict(v) if v else None
        results.append(item)
    return {'total':len(results),'results':results}

@app.get('/api/plans',dependencies=[Depends(require_admin)])
def get_plans():
    with db() as c:rows=c.execute('SELECT profile,label,price_minor,enabled FROM plans ORDER BY price_minor').fetchall()
    return [dict(r) for r in rows]
@app.post('/api/plans',dependencies=[Depends(require_admin)])
def save_plan(p:PlanInput):
    with db() as c:c.execute('INSERT OR REPLACE INTO plans(profile,label,price_minor,enabled) VALUES(?,?,?,?)',(p.profile,p.label,p.price_minor,int(p.enabled)))
    return {'ok':True,'plan':p.model_dump()}

@app.post('/api/payment-events',dependencies=[Depends(require_admin)])
def payment_event(d:PaymentEvent):
    if d.source not in {'coin','bill'}:raise HTTPException(400,'source must be coin or bill')
    router_state=_router_health()
    if not router_state.get('online'):raise HTTPException(503,'RouterOS offline; payment event retained for retry and not credited yet')
    now=datetime.now(timezone.utc).isoformat()
    # One transaction for idempotent event insert, accumulated credit and voucher reservation.
    c=sqlite3.connect(DB_PATH,timeout=15);c.row_factory=sqlite3.Row
    try:
        c.execute('BEGIN IMMEDIATE')
        existing=c.execute('SELECT * FROM payments WHERE event_id=?',(d.event_id,)).fetchone()
        if existing:
            voucher=c.execute('SELECT * FROM vouchers WHERE username=?',(existing['voucher_username'],)).fetchone() if existing['voucher_username'] else None
            c.commit()
            return {'duplicate':True,'state':existing['state'],'voucher_sync_state':voucher['sync_state'] if voucher else None,'voucher':({'username':voucher['username'],'password':voucher['password'],'profile':voucher['profile'],'voucher_code':voucher['voucher_code']} if voucher and voucher['sync_state']=='synced' else None)}
        c.execute("INSERT INTO payments(event_id,device_id,source,amount_minor,state,created_at) VALUES(?,?,?,?,?,?)",(d.event_id,d.device_id,d.source,d.amount_minor,'accepted',now))
        c.execute('INSERT INTO session_balances(session_id,device_id,balance_minor,updated_at) VALUES(?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET balance_minor=session_balances.balance_minor+excluded.balance_minor,updated_at=excluded.updated_at',(d.session_id,d.device_id,d.amount_minor,now))
        bal=c.execute('SELECT balance_minor FROM session_balances WHERE session_id=?',(d.session_id,)).fetchone()['balance_minor']
        plan=c.execute('SELECT * FROM plans WHERE enabled=1 AND price_minor<=? ORDER BY price_minor DESC LIMIT 1',(bal,)).fetchone()
        voucher_data=None
        if plan:
            username=secrets.token_urlsafe(6).replace('-','').replace('_','')[:9];password=secrets.token_urlsafe(8)[:12];code=''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(10))
            c.execute("INSERT INTO vouchers(username,password,profile,enabled,created_at,sync_state,voucher_code) VALUES(?,?,?,1,?,'pending',?)",(username,password,plan['profile'],now,code))
            voucher_id=c.execute('SELECT last_insert_rowid()').fetchone()[0]
            c.execute('UPDATE session_balances SET balance_minor=balance_minor-?,updated_at=? WHERE session_id=?',(plan['price_minor'],now,d.session_id))
            c.execute("UPDATE payments SET state='pending_sync',voucher_username=? WHERE event_id=?",(username,d.event_id))
            voucher_data={'id':voucher_id,'username':username,'password':password,'profile':plan['profile'],'voucher_code':code,'ip_address':None}
            c.execute("UPDATE portal_sessions SET status='pending_sync',updated_at=?,voucher_code=?,detail=NULL WHERE session_id=?",(now,code,d.session_id))
        else:
            c.execute("UPDATE payments SET state='credit' WHERE event_id=?",(d.event_id,))
            c.execute("UPDATE portal_sessions SET status='credit',updated_at=?,detail='Payment credited; waiting for the selected voucher price' WHERE session_id=? AND status IN ('collecting','credit')",(now,d.session_id))
        balance_after=c.execute('SELECT balance_minor FROM session_balances WHERE session_id=?',(d.session_id,)).fetchone()['balance_minor']
        c.commit()
    except sqlite3.IntegrityError:
        c.rollback();raise HTTPException(409,'Voucher/event conflict; retry with a fresh device event ID')
    except Exception:
        c.rollback();raise
    finally:c.close()
    if not voucher_data:return {'accepted':True,'voucher_created':False,'balance_minor':balance_after,'message':'Payment credited; below the cheapest enabled plan price'}
    ok,error=_sync_pending(voucher_data['username'])
    if not ok:
        with db() as c:c.execute("UPDATE portal_sessions SET status='pending_sync',updated_at=?,detail=? WHERE session_id=?",(datetime.now(timezone.utc).isoformat(),error,d.session_id))
    return {'accepted':True,'voucher_created':ok,'voucher_sync_state':'synced' if ok else 'pending','router_error':error,'balance_minor':balance_after,'voucher':{'username':voucher_data['username'],'password':voucher_data['password'] if ok else None,'profile':voucher_data['profile'] if ok else None,'voucher_code':voucher_data['voucher_code'] if ok else None}}

@app.get('/api/analytics',dependencies=[Depends(require_admin)])
def analytics(period:str='day'):
    if period not in {'day','week','month','year'}:raise HTTPException(400,'period must be day, week, month or year')
    with db() as c:rows=c.execute('SELECT created_at,amount_minor,state FROM payments ORDER BY created_at').fetchall()
    buckets={}
    for r in rows:
        try:dt=datetime.fromisoformat(r['created_at'].replace('Z','+00:00')).astimezone(LOCAL_TZ)
        except Exception:continue
        if period=='day':key=dt.strftime('%Y-%m-%d')
        elif period=='week':key=f'{dt.isocalendar().year}-W{dt.isocalendar().week:02d}'
        elif period=='month':key=dt.strftime('%Y-%m')
        else:key=dt.strftime('%Y')
        b=buckets.setdefault(key,{'period':key,'payments':0,'collected_minor':0,'vouchers_synced':0,'pending_sync':0})
        b['payments']+=1;b['collected_minor']+=r['amount_minor']
        if r['state']=='completed':b['vouchers_synced']+=1
        if r['state']=='pending_sync':b['pending_sync']+=1
    return {'period':period,'currency_unit':'minor','series':sorted(buckets.values(),key=lambda x:x['period'])}
@app.get('/api/sales',dependencies=[Depends(require_admin)])
def sales(limit:int=100):
    with db() as c:rows=c.execute('SELECT event_id,device_id,source,amount_minor,state,voucher_username,created_at,detail FROM payments ORDER BY id DESC LIMIT ?',(max(1,min(limit,500)),)).fetchall()
    return [dict(r) for r in rows]

@app.put('/api/hardware/{device}/enabled',dependencies=[Depends(require_admin)])
def hardware_toggle(device:str,state:HardwareToggle):
    if device not in {'coinslot','bill_acceptor','printer'}:raise HTTPException(404,'Unknown device')
    with db() as c:c.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(f'hw_{device}',json.dumps(state.enabled)))
    return {'device':device,'enabled':state.enabled,'note':'Desired state saved; Flutter sends command over SPP when connected'}
@app.get('/api/hardware',dependencies=[Depends(require_admin)])
def hardware_state():
    with db() as c:rows=c.execute("SELECT key,value FROM settings WHERE key LIKE 'hw_%'").fetchall()
    state={'coinslot':True,'bill_acceptor':True,'printer':True}
    for r in rows:state[r['key'][3:]]=json.loads(r['value'])
    return state
