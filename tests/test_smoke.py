"""End-to-end smoke test: every page for every role, plus the main flows.
Run:  python -m pytest -q   (or)   python tests/test_smoke.py
"""
import io
import os
import re
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Visitor, Invoice, Payment, Ticket, Post, Booking, Amenity, Flat  # noqa: E402


def make_app():
    tmp = tempfile.mkdtemp()
    return create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp}/t.db", "UPLOAD_FOLDER": tmp, "TESTING": True})


def login(c, email):
    c.get("/logout")
    r = c.post("/login", data={"email": email, "password": "demo1234"}, follow_redirects=True)
    assert r.status_code == 200 and b"Sign in" not in r.data[:3000] or b"Hello" in r.data, email
    return r


def ok(c, url, *must):
    r = c.get(url, follow_redirects=True)
    assert r.status_code == 200, (url, r.status_code)
    for s in must:
        assert s.encode() in r.data, (url, s)
    return r


def test_all():
    app = make_app()
    c = app.test_client()

    # ---------- login page & bad password
    assert c.get("/login").status_code == 200
    r = c.post("/login", data={"email": "resident@demo.com", "password": "x"}, follow_redirects=True)
    assert b"incorrect" in r.data

    # ---------- resident: every page
    login(c, "resident@demo.com")
    ok(c, "/", "Helpdesk", "Accounts", "Total dues")
    ok(c, "/?days=7"); ok(c, "/?days=365")
    for u in ["/communications/documents", "/communications/documents?tab=flat", "/communications/documents?tab=personal",
              "/communications/posts", "/communications/posts?kind=notices", "/communications/posts/new",
              "/communications/polls", "/communications/polls/new", "/communications/meetings",
              "/communications/meetings?tab=past", "/communications/meetings/new", "/communications/elections",
              "/helpdesk/", "/helpdesk/?status=Active", "/helpdesk/new", "/amenities/", "/amenities/my-bookings",
              "/accounts/dues", "/accounts/receipts", "/accounts/statement", "/gate/my-visitors", "/profile"]:
        ok(c, u)
    # resident must not reach admin or gate console
    r = c.get("/admin/billing", follow_redirects=True)
    assert b"don&#39;t have access" in r.data or b"don't have access" in r.data
    r = c.get("/gate/console", follow_redirects=True)
    assert b"Gate console" not in r.data.split(b"<main")[1][:2000]

    # amenities blocked because demo resident has overdue dues
    ok(c, "/amenities/", "Booking is paused")

    # raise a ticket
    r = c.post("/helpdesk/new", data={"category": "Plumbing", "title": "Test leak", "description": "x"}, follow_redirects=True)
    assert b"Test leak" in r.data
    with app.app_context():
        t = Ticket.query.filter_by(title="Test leak").first()
        tid = t.id
    c.post(f"/helpdesk/{tid}", data={"action": "comment", "body": "Any update?"})

    # post (needs approval)
    r = c.post("/communications/posts/new", data={"title": "Test post", "body": "hello"}, follow_redirects=True)
    assert b"committee approves" in r.data

    # poll create + vote
    r = c.post("/communications/polls/new", data={"question": "Test poll?", "option": ["A", "B"]}, follow_redirects=True)
    assert b"Test poll?" in r.data
    pid = int(re.search(rb"/communications/polls/(\d+)/delete", r.data).group(1))
    with app.app_context():
        from app.models import Poll
        opt = db.session.get(Poll, pid).options[0].id
    r = c.post(f"/communications/polls/{pid}", data={"option": opt}, follow_redirects=True)
    assert b"Your vote" in r.data

    # survey vote
    with app.app_context():
        from app.models import Election
        e = Election.query.filter_by(kind="survey").first()
        answers = {f"q{q.id}": q.options[0].id for q in e.questions}
        eid = e.id
    r = c.post(f"/communications/elections/{eid}", data=answers, follow_redirects=True)
    assert b"response is recorded" in r.data

    # meeting (pending) + RSVP to an approved one
    c.post("/communications/meetings/new", data={"title": "Test meet", "starts_at": "2030-01-01T10:00", "venue": "Hall"})
    with app.app_context():
        from app.models import Meeting
        mid = Meeting.query.filter(Meeting.status == "Approved", Meeting.title.like("Christmas%")).first().id
    r = c.post(f"/communications/meetings/{mid}", data={"answer": "Yes"}, follow_redirects=True)
    assert r.status_code == 200

    # documents: personal folder + upload + download
    c.post("/communications/documents/folder", data={"scope": "personal", "name": "Flat papers"})
    r = c.post("/communications/documents/upload", data={"scope": "personal", "title": "Sale deed",
                                                         "file": (io.BytesIO(b"%PDF-1.4 test"), "deed.pdf")},
               content_type="multipart/form-data", follow_redirects=True)
    assert b"Sale deed" in r.data
    did = int(re.search(rb"/communications/documents/(\d+)/download", r.data).group(1))
    assert c.get(f"/communications/documents/{did}/download").status_code == 200
    # society doc upload forbidden for resident
    assert c.post("/communications/documents/upload", data={"scope": "society"}).status_code == 403

    # visitor approval (seeded waiting courier)
    with app.app_context():
        vid = Visitor.query.filter_by(status="Waiting", name="Amazon courier").first().id
    c.post(f"/gate/visitor/{vid}/approve")
    with app.app_context():
        assert db.session.get(Visitor, vid).status == "Approved"
    # pre-approve guest
    r = c.post("/gate/my-visitors", data={"name": "Test Guest", "kind": "Guest"}, follow_redirects=True)
    code = re.search(rb"entry code (\d{6})", r.data).group(1).decode()

    # offline payment report on one invoice, online pay for the rest
    with app.app_context():
        mine = Flat.query.join(Flat.block).filter(Flat.number == "104").all()
        invs = Invoice.query.filter(Invoice.status == "Unpaid", Invoice.flat_id.in_([f.id for f in mine])).all()
        my_inv = [i for i in invs if i.flat.label == "104"]
        first, rest = my_inv[0].id, [i.id for i in my_inv[1:]]
    r = c.post(f"/accounts/invoices/{first}/mark-paid", data={"method": "UPI", "reference": "UTR1"}, follow_redirects=True)
    assert b"verify your payment" in r.data
    ok(c, "/accounts/dues", "Pending Verification")
    r = c.post("/accounts/checkout", data={"invoice": rest}, follow_redirects=True)
    assert b"Review payment" in r.data
    r = c.post("/accounts/pay", data={"invoice": rest}, follow_redirects=True)
    assert b"Payment successful" in r.data
    with app.app_context():
        p = Payment.query.filter_by(method="Online", reference=None).first() or \
            Payment.query.filter(Payment.reference.like("DEMO%")).first()
        rid = p.id
    ok(c, f"/accounts/receipts/{rid}", "computer-generated receipt")
    ok(c, "/accounts/statement", "Closing balance")

    # ---------- guard
    login(c, "guard@demo.com")
    ok(c, "/", "Gate console")
    with app.app_context():
        fid = Flat.query.first().id
    r = c.post("/gate/console", data={"action": "log", "flat_id": fid, "name": "Zomato", "kind": "Delivery"}, follow_redirects=True)
    assert b"Approval request sent" in r.data
    r = c.post("/gate/console", data={"action": "passcode", "code": code}, follow_redirects=True)
    assert b"checked in" in r.data
    c.post(f"/gate/visitor/{vid}/enter")
    c.post(f"/gate/visitor/{vid}/exit")
    with app.app_context():
        assert db.session.get(Visitor, vid).status == "Exited"
    assert c.get("/helpdesk/").status_code == 403
    assert c.get("/admin/residents", follow_redirects=True).status_code == 200  # redirected away

    # ---------- admin
    login(c, "admin@demo.com")
    ok(c, "/", "Outstanding dues")
    for u in ["/admin/residents", "/admin/residents?q=104", "/admin/billing", "/admin/billing?status=Overdue",
              "/admin/payments", "/admin/amenities", "/admin/approvals", "/admin/settings", "/gate/console",
              "/communications/elections/new", "/admin/residents/template.csv", f"/helpdesk/{tid}",
              "/admin/defaulters", "/admin/defaulters?sort=amount", "/admin/defaulters?sort=flat"]:
        ok(c, u)
    r = c.get("/admin/defaulters")
    assert b"Overdue dues" in r.data and b"Remind" in r.data and b"days" in r.data
    r = c.get("/admin/defaulters?format=csv")
    assert r.mimetype == "text/csv" and b"Days overdue" in r.data.splitlines()[0]
    assert b"/admin/defaulters" in c.get("/").data  # dashboard links to it
    # verify the offline payment
    with app.app_context():
        pay = Payment.query.filter_by(status="Pending").first()
        pay_id = pay.id
    c.post("/admin/payments", data={"action": "verify", "payment_id": pay_id})
    with app.app_context():
        assert db.session.get(Payment, pay_id).status == "Verified"
        assert db.session.get(Payment, pay_id).invoice.status == "Paid"
    # resolve the ticket
    c.post(f"/helpdesk/{tid}", data={"action": "update", "status": "Resolved", "assigned_to": "Plumber"})
    # approve pending post + booking
    with app.app_context():
        post_id = Post.query.filter_by(title="Test post").first().id
        bk = Booking.query.filter_by(status="Pending").first().id
    c.post("/admin/approvals", data={"kind": "post", "id": post_id, "decision": "approve"})
    c.post("/admin/approvals", data={"kind": "booking", "id": bk, "decision": "approve"})
    with app.app_context():
        assert db.session.get(Post, post_id).status == "Approved"
        assert db.session.get(Booking, bk).status == "Confirmed"
    # bulk invoices
    due = (date.today() + timedelta(days=20)).isoformat()
    r = c.post("/admin/billing", data={"action": "bulk", "title": "Maintenance – Jan", "mode": "sqft", "rate": "3.5",
                                      "due_on": due}, follow_redirects=True)
    assert b"Generated 60 invoice" in r.data
    # add resident + CSV import
    r = c.post("/admin/residents", data={"action": "add", "name": "New Person", "email": "new@x.com", "role": "tenant",
                                        "block": "F", "number": "101"}, follow_redirects=True)
    assert b"Temporary password" in r.data
    csv_data = b"block,flat,area_sqft,name,email,phone,role\nG,1,900,CSV One,csv1@x.com,1,owner\n"
    r = c.post("/admin/residents", data={"action": "import", "csv": (io.BytesIO(csv_data), "r.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    assert b"csv1@x.com" in r.data
    # edit member, edit flat, reset password -> forced password change on first sign-in
    with app.app_context():
        from app.models import Membership, User
        nm = Membership.query.join(User).filter(User.email == "new@x.com").first()
        nm_id, fl_id = nm.id, nm.flat_id
    r = c.post("/admin/residents", data={"action": "edit_member", "membership_id": nm_id, "name": "New Person Edited",
                                        "email": "new2@x.com", "phone": "9876543210", "role": "owner", "block": "F", "number": "102"},
               follow_redirects=True)
    assert b"Saved changes" in r.data and b"New Person Edited" in r.data
    r = c.post("/admin/residents", data={"action": "edit_flat", "flat_id": fl_id, "block": "F", "number": "101A", "area_sqft": "999"},
               follow_redirects=True)
    assert b"F-101A updated" in r.data
    # single-building societies: empty block shows the plain number
    r = c.post("/admin/residents", data={"action": "edit_flat", "flat_id": fl_id, "block": "", "number": "777", "area_sqft": "999"},
               follow_redirects=True)
    assert b"Flat 777 updated" in r.data
    r = c.post("/admin/residents", data={"action": "add", "name": "No Block", "email": "nb@x.com", "role": "owner",
                                        "block": "", "number": "778"}, follow_redirects=True)
    assert b"Temporary password" in r.data
    with app.app_context():
        from app.models import Membership, User
        assert Membership.query.join(User).filter(User.email == "nb@x.com").first().flat.label == "778"
    r = c.post("/admin/residents", data={"action": "reset_password", "membership_id": nm_id}, follow_redirects=True)
    assert b"Send on WhatsApp" in r.data and b"wa.me/919876543210" in r.data
    temp = re.search(rb'class="pw">([^<]+)<', r.data).group(1).decode()
    c2 = app.test_client()
    c2.post("/login", data={"email": "new2@x.com", "password": temp})
    r = c2.get("/", follow_redirects=True)
    assert b"set your own password" in r.data and b"Change password" in r.data
    c2.post("/profile", data={"name": "New Person Edited", "current_password": temp, "new_password": "mynewpass1"})
    assert c2.get("/").status_code == 200

    # amenity add + settings
    c.post("/admin/amenities", data={"name": "Tennis", "capacity": "2", "open_hour": "6", "close_hour": "21", "slot_minutes": "60"})
    with app.app_context():
        assert Amenity.query.filter_by(name="Tennis").first()
    c.post("/admin/settings", data={"name": "EKTA APARTMENT", "city": "Chennai"})  # turns off amenity block
    # election create
    r = c.post("/communications/elections/new", data={"title": "Treasurer vote", "kind": "election",
                                                     "questions": "Treasurer\nA\nB"}, follow_redirects=True)
    assert b"Treasurer vote" in r.data
    # admin notice
    r = c.post("/communications/posts/new", data={"title": "Lift maintenance", "body": "x", "is_notice": "1"}, follow_redirects=True)
    assert b"Post published" in r.data

    # ---------- resident again: now amenity booking works (rule switched off), rate ticket
    login(c, "resident@demo.com")
    with app.app_context():
        gym = Amenity.query.filter_by(name="Gym").first().id
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    r = c.post(f"/amenities/{gym}", data={"day": tomorrow, "h": "7", "m": "0", "guests": "1"}, follow_redirects=True)
    assert b"booked for" in r.data
    r = c.post(f"/helpdesk/{tid}", data={"action": "rate", "rating": "5", "feedback": "Quick"}, follow_redirects=True)
    assert "★★★★★".encode() in r.data
    ok(c, "/", "Notices")
    # switch society (multi-tenant)
    r = c.get("/profile")
    other = re.findall(rb"/switch/(\d+)", r.data)
    assert other
    r = c.get(f"/switch/{other[-1].decode()}", follow_redirects=True)
    assert b"Lakeview Towers" in r.data
    ok(c, "/helpdesk/")   # isolated: no Green Meadows tickets
    assert b"Test leak" not in c.get("/helpdesk/").data
    # tenant
    login(c, "tenant@demo.com")
    ok(c, "/"); ok(c, "/accounts/dues")
    # sign out must also forget "Keep me signed in"
    c.get("/logout")
    c.post("/login", data={"email": "resident@demo.com", "password": "demo1234", "remember": "on"})
    c.get("/logout")
    c.delete_cookie("session")  # like closing the browser
    r = c.get("/")
    assert r.status_code == 302 and "/login" in r.headers["Location"], "still signed in after logout"
    # menu order: Accounts right after Home
    login(c, "resident@demo.com")
    side = c.get("/").data.split(b'<aside')[1].split(b'</aside>')[0]
    assert side.index(b">Home<") < side.index(b">Accounts<") < side.index(b">Gate<") < side.index(b">Communications<"), "Accounts not under Dashboard"
    assert b"Abdul" in c.get("/").data and b"EKTA APARTMENT" in side and b"Flat 104" in side
    print("ALL SMOKE TESTS PASSED")


if __name__ == "__main__":
    test_all()
