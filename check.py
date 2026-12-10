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
