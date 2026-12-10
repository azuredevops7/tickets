"""Black-box test of G1-G5 against a running server.  Usage: python load_test.py [base_url]
Start the server first with a short TTL:  HOLD_TTL_SECONDS=3 uvicorn app:app
"""
import sys, time, uuid
from concurrent.futures import ThreadPoolExecutor
import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
TTL_WAIT = 5  # must exceed server HOLD_TTL_SECONDS
cl = httpx.Client(base_url=BASE, timeout=60, limits=httpx.Limits(max_connections=200, keepalive_expiry=0), transport=httpx.HTTPTransport(retries=3))


def user(name):
    r = cl.post("/signup", json={"email": f"{name}-{uuid.uuid4().hex[:8]}@x.io", "password": "password123"})
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["token"]}


def check(label, ok):
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        check.failed = True
check.failed = False

org = user("org")
CAP, USERS = 50, 200

# ---- G1: 200 users race for 50 seats, 1-3 seats each
ev = cl.post("/events", json={"name": "Rush", "capacity": CAP}, headers=org).json()
with ThreadPoolExecutor(4) as ex:
    heads = list(ex.map(lambda _: user("u"), range(USERS)))

def grab(i):
    r = cl.post(f"/events/{ev['id']}/holds", json={"seats": 1 + i % 3}, headers=heads[i])
    return r.status_code, (r.json() if r.status_code == 201 else None)

with ThreadPoolExecutor(100) as ex:
    res = list(ex.map(grab, range(USERS)))
ok_holds = [(i, b) for i, (s, b) in enumerate(res) if s == 201]
seats = sum(b["seats"] for _, b in ok_holds)
check(f"G1 oversell: granted {seats} <= {CAP}", seats <= CAP)
from collections import Counter; print("status counts", Counter(s for s, _ in res)); check("G1 only 201/409 returned", {s for s, _ in res} <= {201, 409})
rec = cl.get(f"/events/{ev['id']}/reconcile", headers=org).json()
check(f"G5 reconcile after race {rec}", rec["reconciled"] and rec["available_from_rows"] == CAP - seats)

# ---- last seat: 30 users, 1 seat left
ev2 = cl.post("/events", json={"name": "Last", "capacity": 1}, headers=org).json()
with ThreadPoolExecutor(30) as ex:
    codes = list(ex.map(lambda i: cl.post(f"/events/{ev2['id']}/holds", json={"seats": 1}, headers=heads[i]).status_code, range(30)))
check(f"G1 last seat: exactly one winner ({codes.count(201)})", codes.count(201) == 1)

# ---- G3: same confirm key fired 20x concurrently -> one booking
i0, h0 = ok_holds[0]
key = str(uuid.uuid4())
with ThreadPoolExecutor(20) as ex:
    outs = list(ex.map(lambda _: cl.post(f"/holds/{h0['id']}/confirm", headers={**heads[i0], "Idempotency-Key": key}), range(20)))
ids = {o.json()["id"] for o in outs if o.status_code == 200}
check(f"G3 idempotent confirm ({len(ids)} booking id, {sum(o.status_code==200 for o in outs)}x200)", len(ids) == 1 and all(o.status_code == 200 for o in outs))
mine = cl.get("/me/bookings", headers=heads[i0]).json()
check("G3 exactly one booking row for user", len(mine["bookings"]) == 1)
r = cl.post(f"/holds/{h0['id']}/confirm", headers={**heads[i0], "Idempotency-Key": "other"})
check("G3 new key on already-confirmed hold refused", r.status_code == 409)

# ---- G4: owners only
i1, h1 = ok_holds[1]
other = heads[(i1 + 1) % USERS]
check("G4 foreign confirm refused", cl.post(f"/holds/{h1['id']}/confirm", headers={**other, "Idempotency-Key": "k"}).status_code == 403)
check("G4 foreign cancel hold refused", cl.post(f"/holds/{h1['id']}/cancel", headers=other).status_code == 403)
check("G4 foreign cancel booking refused", cl.post(f"/bookings/{list(ids)[0]}/cancel", headers=other).status_code == 403)
check("G4 unauthenticated refused", cl.get("/events").status_code == 401)

# ---- cancel hold returns seats
before = cl.get(f"/events/{ev['id']}", headers=org).json()["available"]
cl.post(f"/holds/{h1['id']}/cancel", headers=heads[i1])
after = cl.get(f"/events/{ev['id']}", headers=org).json()["available"]
check(f"cancel hold returns seats ({before}->{after})", after == before + h1["seats"])
cl.post(f"/holds/{h1['id']}/cancel", headers=heads[i1])
check("double cancel doesn't double-release", cl.get(f"/events/{ev['id']}", headers=org).json()["available"] == after)

# ---- cancel booking returns seats
cl.post(f"/bookings/{list(ids)[0]}/cancel", headers=heads[i0])
check("cancel booking returns seats", cl.get(f"/events/{ev['id']}", headers=org).json()["available"] == after + h0["seats"])

# ---- G2: TTL expiry
print(f"waiting {TTL_WAIT}s for TTLs ...")
time.sleep(TTL_WAIT)
e = cl.get(f"/events/{ev['id']}", headers=org).json()
check(f"G2 expired holds released ({e})", e["active_holds"] == 0 and e["available"] == CAP - 0 - e["confirmed_bookings"])
r = cl.post(f"/holds/{ok_holds[5][1]['id']}/confirm", headers={**heads[ok_holds[5][0]], "Idempotency-Key": "late"})
check("G2 confirming expired hold refused", r.status_code == 409)
check("G2 seats bookable again", cl.post(f"/events/{ev['id']}/holds", json={"seats": 3}, headers=org).status_code == 201)
rec = cl.get(f"/events/{ev['id']}/reconcile", headers=org).json()
check(f"G5 final reconcile {rec}", rec["reconciled"])

sys.exit(1 if check.failed else 0)
