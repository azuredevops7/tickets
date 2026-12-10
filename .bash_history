A=$(curl -s -X POST localhost:8000/signup -H 'content-type: application/json' \
  -d '{"email":"a@x.io","password":"password123"}' | python -c "import sys,json;print(json.load(sys.stdin)['token'])")
apt install python3 -y
curl -s -X POST localhost:8000/signup -H 'content-type: application/json'   -d '{"email":"a@x.io","password":"password123"}' | python -c "import sys,json;print(json.load(sys.stdin)['token'])")
curl -s -X POST localhost:8000/signup -H 'content-type: application/json'   -d '{"email":"a@x.io","password":"password123"}' | python -c "import sys,json;print(json.load(sys.stdin)['token'])
curl -s -X POST localhost:8000/signup -H 'content-type: application/json'   -d '{"email":"a@x.io","password":"password123"}' | python -c "import sys,json;print(json.load(sys.stdin)['token']
curl -s -X POST localhost:8000/signup -H 'content-type: application/json'   -d '{"email":"b@x.io","password":"password123"}' | python -c "import sys,json;print(json.load(sys.stdin)['token']
uvicorn app:app --host 0.0.0.0 --port 8000
sudo apt install python3-full python3-venv   # if not already installed
python3 -m venv .venv
source .venv/bin/activate
pip install fastapi uvicorn requests
uvicorn app:app --host 0.0.0.0 --port 8000
apt update -y && apt upgrade -y
vim app.py
vim loadtest.py
sudo apt install python3-full python3-venv   # if not already installed
python3 -m venv .venv
source .venv/bin/activate
pip install fastapi uvicorn requests
uvicorn app:app --host 0.0.0.0 --port 8000
H='content-type: application/json'
tok() { python -c "import sys,json;print(json.load(sys.stdin)['token'])"; }
id()  { python -c "import sys,json;print(json.load(sys.stdin)['id'])"; }
A=$(curl -s -X POST localhost:8000/signup -H "$H" -d '{"email":"a1@x.io","password":"password123"}' | tok)
B=$(curl -s -X POST localhost:8000/signup -H "$H" -d '{"email":"b1@x.io","password":"password123"}' | tok)
EV=$(curl -s -X POST localhost:8000/events -H "Authorization: Bearer $A" -H "$H" \
  -d '{"name":"Concert","capacity":2}' | id)
HOLD=$(curl -s -X POST localhost:8000/events/$EV/holds -H "Authorization: Bearer $A" -H "$H" \
  -d '{"seats":2}' | id)
curl -s localhost:8000/events/$EV -H "Authorization: Bearer $A"
curl -s -i -X POST localhost:8000/events/$EV/holds -H "Authorization: Bearer $B" -H "$H" -d '{"seats":1}' | head -1
curl -s -i -X POST localhost:8000/holds/$HOLD/confirm   -H "Authorization: Bearer $B" -H "Idempotency-Key: hack" | head -1
curl -s -X POST localhost:8000/holds/$HOLD/confirm -H "Authorization: Bearer $A" -H "Idempotency-Key: abc"
echo
curl -s -X POST localhost:8000/holds/$HOLD/confirm -H "Authorization: Bearer $A" -H "Idempotency-Key: abc"
EV2=$(curl -s -X POST localhost:8000/events -H "Authorization: Bearer $A" -H "$H" -d '{"name":"Expiry","capacity":2}' | id)
curl -s -X POST localhost:8000/events/$EV2/holds -H "Authorization: Bearer $A" -H "$H" -d '{"seats":2}'
curl -s localhost:8000/events/$EV2 -H "Authorization: Bearer $A"      # available: 0
sleep 12                                                              # longer than your TTL
curl -s localhost:8000/events/$EV2 -H "Authorization: Bearer $A"      # available: 2 again
curl -s localhost:8000/events/$EV/reconcile -H "Authorization: Bearer $A"
curl -s localhost:8000/me/bookings -H "Authorization: Bearer $A"   # A's holds and bookings
curl -s localhost:8000/me/bookings -H "Authorization: Bearer $B"   # B's own only, so empty here
echo $EV
echo $HOLD
curl -s localhost:8000/events/$EV -H "Authorization: Bearer $A"
{"id":"...","name":"Concert","capacity":2,"active_holds":2,"confirmed_bookings":0,"available":0}
curl -s localhost:8000/events/$EV -H "Authorization: Bearer $A"
curl -i localhost:8000/events/$EV -H "Authorization: Bearer $A"
curl -s localhost:8000/events/$EV -H "Authorization: Bearer $A" | python -m json.tool
echo "A=$A"; echo "EV=$EV"; echo "HOLD=$HOLD"
H='content-type: application/json'
tok() { python -c "import sys,json;print(json.load(sys.stdin)['token'])"; }
id()  { python -c "import sys,json;print(json.load(sys.stdin)['id'])"; }
curl -s -X POST localhost:8000/signup -H "$H" -d '{"email":"a2@x.io","password":"password123"}'
curl -s -X POST localhost:8000/login -H "$H" -d '{"email":"a1@x.io","password":"password123"}'
A=$(curl -s -X POST localhost:8000/login -H "$H" -d '{"email":"a1@x.io","password":"password123"}' | tok)
B=$(curl -s -X POST localhost:8000/signup -H "$H" -d '{"email":"b2@x.io","password":"password123"}' | tok)
echo $A
EV=$(curl -s -X POST localhost:8000/events -H "Authorization: Bearer $A" -H "$H" -d '{"name":"Concert","capacity":2}' | id)
echo $EV
HOLD=$(curl -s -X POST localhost:8000/events/$EV/holds -H "Authorization: Bearer $A" -H "$H" -d '{"seats":2}' | id)
echo $HOLD
curl -s localhost:8000/events/$EV -H "Authorization: Bearer $A" | python -m json.tool
echo "A=[$A]"; echo "EV=[$EV]"; echo "HOLD=[$HOLD]"
cat > check.py <<'EOF'
import httpx, uuid, time
c = httpx.Client(base_url="http://localhost:8000", timeout=30)

def user():
    r = c.post("/signup", json={"email": f"{uuid.uuid4().hex[:8]}@x.io", "password": "password123"})
    print("signup ->", r.status_code, r.text[:100]) if r.status_code != 201 else None
    return {"Authorization": "Bearer " + r.json()["token"]}

def show(label, ok, extra=""):
    print(("PASS  " if ok else "FAIL  ") + label, extra)

A, B = user(), user()
ev = c.post("/events", json={"name": "Concert", "capacity": 2}, headers=A).json()
hold = c.post(f"/events/{ev['id']}/holds", json={"seats": 2}, headers=A).json()
print("event:", ev["id"], "| hold:", hold["id"], "| ttl:", hold["ttl_seconds_remaining"], "s")

e = c.get(f"/events/{ev['id']}", headers=A).json()
show("1 availability is 0", e["available"] == 0, e)
r = c.post(f"/events/{ev['id']}/holds", json={"seats": 1}, headers=B)
show("1 B refused, sold out (409)", r.status_code == 409, r.status_code)

r = c.post(f"/holds/{hold['id']}/confirm", headers={**B, "Idempotency-Key": "hack"})
show("2 B cannot confirm A's hold (403)", r.status_code == 403, r.status_code)

h = {**A, "Idempotency-Key": "abc"}
b1 = c.post(f"/holds/{hold['id']}/confirm", headers=h).json()
b2 = c.post(f"/holds/{hold['id']}/confirm", headers=h).json()
show("3 same key -> same booking", b1["id"] == b2["id"], b1["id"])
mine = c.get("/me/bookings", headers=A).json()
show("3 exactly one booking", len(mine["bookings"]) == 1)
show("6 B sees none of A's", c.get("/me/bookings", headers=B).json() == {"holds": [], "bookings": []})

ev2 = c.post("/events", json={"name": "Expiry", "capacity": 2}, headers=A).json()
h2 = c.post(f"/events/{ev2['id']}/holds", json={"seats": 2}, headers=A).json()
wait = h2["ttl_seconds_remaining"] + 2
print(f"waiting {wait:.0f}s for the hold to expire ...")
time.sleep(wait)
e2 = c.get(f"/events/{ev2['id']}", headers=A).json()
show("4 seats back after TTL", e2["available"] == 2, e2)

for eid in (ev["id"], ev2["id"]):
    show("5 reconciled", c.get(f"/events/{eid}/reconcile", headers=A).json()["reconciled"])
EOF

python check.py
curl -i -X POST localhost:8000/signup -H 'content-type: application/json' -d '{"email":"z9@x.io","password":"password123"}'
H='content-type: application/json'
tok() { python -c "import sys,json;print(json.load(sys.stdin)['token'])"; }
id()  { python -c "import sys,json;print(json.load(sys.stdin)['id'])"; }
curl -s -X POST localhost:8000/signup -H "$H" -d '{"email":"a2@x.io","password":"password123"}'
ls
rm -rf snap/
s
ls
