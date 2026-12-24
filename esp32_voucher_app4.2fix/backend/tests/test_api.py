import os
import tempfile
from pathlib import Path

_tmp_db = tempfile.NamedTemporaryFile(prefix='voucher_ci_', suffix='.sqlite', delete=False)
_tmp_db.close()
os.environ['DB_PATH'] = _tmp_db.name
os.environ['TOKEN_KEY'] = 'ci-test-key-only-not-for-deployment'
os.environ['ADMIN_PASSWORD'] = 'VoucherAdmin2026!'
os.environ['ADMIN_USER'] = 'admin'

from fastapi.testclient import TestClient
import main

client = TestClient(main.app)

def admin_headers():
    r=client.post('/auth/login',json={'username':'admin','password':'VoucherAdmin2026!'})
    assert r.status_code==200
    return {'Authorization':f"Bearer {r.json()['access_token']}"}

def test_payment_rejected_when_router_offline(monkeypatch):
    h=admin_headers()
    monkeypatch.setattr(main,'_router_health',lambda:{'online':False,'error':'test offline'})
    r=client.post('/api/payment-events',headers=h,json={'event_id':'off-1','device_id':'esp','session_id':'s-off','source':'coin','amount_minor':1000})
    assert r.status_code==503

def test_session_credit_is_idempotent_and_reserves_one_voucher(monkeypatch):
    h=admin_headers()
    monkeypatch.setattr(main,'_router_health',lambda:{'online':True})
    monkeypatch.setattr(main,'_sync_pending',lambda username:(False,'test RouterOS sync pending'))
    a=client.post('/api/payment-events',headers=h,json={'event_id':'evt-1','device_id':'esp','session_id':'buyer-1','source':'coin','amount_minor':500})
    assert a.status_code==200 and a.json()['balance_minor']==500
    b=client.post('/api/payment-events',headers=h,json={'event_id':'evt-2','device_id':'esp','session_id':'buyer-1','source':'bill','amount_minor':500})
    assert b.status_code==200 and b.json()['voucher_sync_state']=='pending'
    dup=client.post('/api/payment-events',headers=h,json={'event_id':'evt-2','device_id':'esp','session_id':'buyer-1','source':'bill','amount_minor':500})
    assert dup.status_code==200 and dup.json()['duplicate'] is True
    other=client.post('/api/payment-events',headers=h,json={'event_id':'evt-3','device_id':'esp','session_id':'buyer-2','source':'coin','amount_minor':500})
    assert other.status_code==200 and other.json()['balance_minor']==500
    assert len(client.get('/api/vouchers',headers=h).json())==1
    assert client.get('/api/dashboard',headers=h).json()['unspent_credit_minor']==500
    assert client.get('/api/analytics?period=day',headers=h).status_code==200


def test_single_code_portal_validation_and_visibility(monkeypatch):
    h=admin_headers()
    monkeypatch.setattr(main,'_router_add_voucher',lambda voucher:None)
    created=client.post('/api/vouchers',headers=h,json={'profile':'default'})
    assert created.status_code==200
    data=created.json()
    assert data['router_synced'] is True and len(data['voucher_code'])==10
    valid=client.post('/api/portal/vouchers/validate',json={'code':data['voucher_code'].lower()})
    assert valid.status_code==200 and valid.json()['valid'] is True
    assert valid.json()['username']==data['username']
    invalid=client.post('/api/portal/vouchers/validate',json={'code':'NOTACODE00'})
    assert invalid.status_code==200 and invalid.json()['valid'] is False


def test_portal_coin_session_claim_and_payment_status(monkeypatch):
    h=admin_headers()
    monkeypatch.setattr(main,'_router_health',lambda:{'online':True})
    start=client.post('/api/portal/payment/start')
    assert start.status_code==200
    sid=start.json()['session_id']
    pending=client.get('/api/portal/payment-requests',headers=h)
    assert any(x['session_id']==sid for x in pending.json())
    claim=client.post(f'/api/portal/payment-requests/{sid}/claim',headers=h)
    assert claim.status_code==200
    payment=client.post('/api/payment-events',headers=h,json={'event_id':'portal-evt-1','device_id':'esp','session_id':sid,'source':'coin','amount_minor':10})
    assert payment.status_code==200
    status=client.get(f'/api/portal/payment/{sid}')
    assert status.status_code==200 and status.json()['status']=='credit'


def test_disabled_voucher_code_is_not_accepted(monkeypatch):
    h=admin_headers()
    monkeypatch.setattr(main,'_router_add_voucher',lambda voucher:None)
    created=client.post('/api/vouchers',headers=h,json={'profile':'default'}).json()
    disabled=client.put(f"/api/vouchers/{created['username']}/enabled",headers=h,json={'enabled':False})
    assert disabled.status_code==200
    result=client.post('/api/portal/vouchers/validate',json={'code':created['voucher_code']})
    assert result.status_code==200 and result.json()['valid'] is False


def test_stale_portal_session_can_rebind_and_old_session_expires(monkeypatch):
    import datetime
    h=admin_headers()
    old=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(minutes=16)).isoformat()
    with main.db() as c:c.execute("UPDATE portal_sessions SET created_at=? WHERE status IN ('waiting_bridge','collecting','credit','pending_sync')",(old,))
    sid=client.post('/api/portal/payment/start').json()['session_id']
    assert client.post(f'/api/portal/payment-requests/{sid}/claim',headers=h).status_code==200
    old=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(seconds=20)).isoformat()
    with main.db() as c:c.execute('UPDATE portal_sessions SET updated_at=? WHERE session_id=?',(old,sid))
    requests=client.get('/api/portal/payment-requests',headers=h).json()
    assert any(x['session_id']==sid for x in requests)
    rebound=client.post(f'/api/portal/payment-requests/{sid}/claim',headers=h)
    assert rebound.status_code==200 and rebound.json()['status']=='collecting'
    with main.db() as c:c.execute('UPDATE portal_sessions SET created_at=? WHERE session_id=?',((datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(minutes=16)).isoformat(),sid))
    next_session=client.post('/api/portal/payment/start')
    assert next_session.status_code==200
    with main.db() as c:state=c.execute('SELECT status FROM portal_sessions WHERE session_id=?',(sid,)).fetchone()['status']
    assert state=='expired'
    new_sid=next_session.json()['session_id']
    too_old=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(minutes=16)).isoformat()
    with main.db() as c:c.execute('UPDATE portal_sessions SET created_at=? WHERE session_id=?',(too_old,new_sid))
    expired=client.get(f'/api/portal/payment/{new_sid}')
    assert expired.status_code==200 and expired.json()['status']=='expired'


def test_existing_database_gets_voucher_codes(tmp_path):
    import sqlite3, subprocess, sys
    old_db=tmp_path/'old.sqlite'
    conn=sqlite3.connect(old_db)
    conn.execute('CREATE TABLE vouchers(id INTEGER PRIMARY KEY,username TEXT UNIQUE NOT NULL,password TEXT NOT NULL,profile TEXT NOT NULL,ip_address TEXT,enabled INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,sync_state TEXT NOT NULL DEFAULT \'local\',payment_id INTEGER)')
    conn.execute("INSERT INTO vouchers(username,password,profile,created_at) VALUES('legacy-user','secret','default','2024-01-01T00:00:00+00:00')")
    conn.commit();conn.close()
    env=os.environ.copy();env['DB_PATH']=str(old_db);env['TOKEN_KEY']='migration-test-key'
    subprocess.run([sys.executable,'-c','import main'],cwd=Path(main.__file__).parent,env=env,check=True,capture_output=True,text=True)
    conn=sqlite3.connect(old_db)
    code=conn.execute("SELECT voucher_code FROM vouchers WHERE username='legacy-user'").fetchone()[0]
    conn.close()
    assert code and len(code)==10
