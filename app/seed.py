"""Demo data so every screen has something to show. Runs only when the database is empty."""
import random
from datetime import date, datetime, timedelta
from .extensions import db
from .models import (Society, Block, Flat, User, Membership, Ticket, TicketComment, Post, PostComment, Poll,
                     PollOption, PollVote, Meeting, Election, ElectionQuestion, ElectionOption, Amenity, Booking,
                     Invoice, Payment, Visitor, Folder, Document)

DEMO_PASSWORD = "demo1234"


def _user(name, email, phone):
    u = User(name=name, email=email, phone=phone)
    u.set_password(DEMO_PASSWORD)
    db.session.add(u)
    return u


def seed_if_empty():
    if Society.query.first():
        return
    rnd = random.Random(7)
    today = date.today()
    now = datetime.now()

    s = Society(name="EKTA APARTMENT", city="Chennai")
    s2 = Society(name="Lakeview Towers", city="Chennai")
    db.session.add_all([s, s2])
    db.session.flush()

    flats = []
    for bname in "ABCDE":
        b = Block(society_id=s.id, name=bname)
        db.session.add(b)
        db.session.flush()
        for floor in range(1, 5):
            for n in range(1, 4):
                f = Flat(society_id=s.id, block_id=b.id, number=f"{floor}0{n}", area_sqft=rnd.choice([880, 1050, 1250, 1450]))
                db.session.add(f)
                flats.append(f)
    b2 = Block(society_id=s2.id, name="T1")
    db.session.add(b2)
    db.session.flush()
    f2 = Flat(society_id=s2.id, block_id=b2.id, number="1201", area_sqft=1300)
    db.session.add(f2)
    db.session.flush()

    my_flat = next(f for f in flats if f.block.name == "C" and f.number == "302")
    my_flat.number = "104"  # demo resident's flat: C-104

    admin = _user("Priya Raman", "admin@demo.com", "9000000001")
    resident = _user("Abdul", "resident@demo.com", "9000000002")
    tenant = _user("Arjun Mehta", "tenant@demo.com", "9000000003")
    guard = _user("Ravi (Main Gate)", "guard@demo.com", "9000000004")
    neighbours = [_user(n, f"{n.split()[0].lower()}@demo.com", f"90000001{i:02d}") for i, n in enumerate(
        ["Lakshmi Iyer", "Karthik Subramanian", "Fatima Sheikh", "Rahul Nair", "Divya Menon", "Suresh Babu",
         "Anitha Krishnan", "Vikram Reddy"])]
    db.session.flush()

    admin_flat = next(f for f in flats if f.block.name == "A" and f.number == "101")
    db.session.add_all([
        Membership(user_id=admin.id, society_id=s.id, flat_id=admin_flat.id, role="admin", since=today - timedelta(days=980)),
        Membership(user_id=resident.id, society_id=s.id, flat_id=my_flat.id, role="owner", since=today - timedelta(days=975)),
        Membership(user_id=resident.id, society_id=s2.id, flat_id=f2.id, role="owner", since=today - timedelta(days=120)),
        Membership(user_id=tenant.id, society_id=s.id, flat_id=next(f for f in flats if f.label == "B-201").id, role="tenant"),
        Membership(user_id=guard.id, society_id=s.id, role="guard"),
    ])
    nb_flats = rnd.sample([f for f in flats if f not in (my_flat, admin_flat)], len(neighbours))
    for u, f in zip(neighbours, nb_flats):
        db.session.add(Membership(user_id=u.id, society_id=s.id, flat_id=f.id, role="owner"))
    db.session.flush()

    # ---- Amenities
    am = [
        Amenity(society_id=s.id, name="Clubhouse – Indoor games", icon="dice", capacity=4, open_hour=6, close_hour=22,
                slot_minutes=60, description="Table tennis, carrom, chess and board games."),
        Amenity(society_id=s.id, name="Gym", icon="dumbbell", capacity=8, open_hour=5, close_hour=22, slot_minutes=60,
                description="Cardio and weights. Please carry a towel."),
        Amenity(society_id=s.id, name="Swimming pool", icon="pool", capacity=10, open_hour=6, close_hour=20,
                slot_minutes=60, description="Swimming cap mandatory. Children under 12 with an adult."),
        Amenity(society_id=s.id, name="Badminton court", icon="shuttle", capacity=1, open_hour=6, close_hour=22,
                slot_minutes=60, description="Indoor synthetic court."),
        Amenity(society_id=s.id, name="Party hall", icon="party", capacity=1, open_hour=9, close_hour=23,
                slot_minutes=240, fee=1500, requires_approval=True,
                description="Seats 80. Booking needs committee approval."),
    ]
    db.session.add_all(am)
    db.session.flush()

    # ---- Invoices & payments
    def month_bills(flat, overdue_for_me):
        bills = [("Maintenance Charges – Jun'26", today - timedelta(days=165), 1253.16)]
        for label, days in [("Jul'26 & Aug'26", 126), ("Sep'26 & Oct'26", 94), ("Nov'26 & Dec'26", 23)]:
            bills.append((f"Maintenance Charges – {label}", today - timedelta(days=days), 5012.64))
        for title, due, amt in bills:
            inv = Invoice(society_id=s.id, flat_id=flat.id, title=title, amount=amt, issued_on=due - timedelta(days=15),
                          due_on=due)
            db.session.add(inv)
            db.session.flush()
            if not overdue_for_me and rnd.random() < 0.75:
                p = Payment(society_id=s.id, flat_id=flat.id, invoice_id=inv.id, amount=amt, method="Online",
                            reference="SEED", status="Verified", paid_on=due - timedelta(days=3))
                db.session.add(p)
                db.session.flush()
                p.receipt_no = f"RCP-{s.id:02d}-{p.id:05d}"
                inv.status = "Paid"
    for f in flats:
        month_bills(f, f is my_flat)
    # one older paid bill for the demo resident, so receipts are not empty
    old = Invoice(society_id=s.id, flat_id=my_flat.id, title="Maintenance Charges – May'26", amount=1253.16,
                  issued_on=today - timedelta(days=210), due_on=today - timedelta(days=195), status="Paid")
    db.session.add(old)
    db.session.flush()
    p = Payment(society_id=s.id, flat_id=my_flat.id, invoice_id=old.id, amount=1253.16, method="UPI",
                reference="UPI-77813", status="Verified", paid_on=today - timedelta(days=197))
    db.session.add(p)
    db.session.flush()
    p.receipt_no = f"RCP-{s.id:02d}-{p.id:05d}"

    # ---- Tickets
    tickets = [
        ("Electrical", "Calling bell not working", "Resolved", 4), ("Electrical", "Bedroom light switch sparking", "Closed", 11),
        ("Plumbing", "Bathroom water leakage problem", "Resolved", 6), ("Common area", "Corridor lights not working in C block", "Closed", 9),
        ("Other", "Bedroom door lock problem", "Resolved", 5), ("Other", "Car parking marking faded", "Closed", 14),
    ]
    for cat, title, st, days in tickets:
        t = Ticket(society_id=s.id, flat_id=my_flat.id, raised_by=resident.id, category=cat, title=title,
                   description=f"{title}. Please send someone to check.", status=st, assigned_to="Facility team",
                   is_common_area=cat == "Common area", created_at=now - timedelta(days=days),
                   updated_at=now - timedelta(days=days - 1))
        db.session.add(t)
        db.session.flush()
        db.session.add(TicketComment(ticket_id=t.id, user_id=admin.id, body="Technician assigned.",
                                     created_at=now - timedelta(days=days - 0.2)))
        db.session.add(TicketComment(ticket_id=t.id, user_id=admin.id, body=f"Status changed from Open to {st}.",
                                     created_at=now - timedelta(days=days - 1)))
    for i, (cat, title, st) in enumerate([("Plumbing", "Kitchen sink blocked", "Open"),
                                          ("Lift", "B block lift making noise", "In Progress"),
                                          ("Security", "Main gate boom barrier stuck", "Hold"),
                                          ("Housekeeping", "Garbage not collected on 3rd floor", "Re Opened")]):
        db.session.add(Ticket(society_id=s.id, flat_id=nb_flats[i].id, raised_by=neighbours[i].id, category=cat,
                              title=title, status=st, created_at=now - timedelta(days=i + 1)))

    # ---- Posts
    posts = [
        (admin, admin_flat, True, "Water supply interruption on Saturday 10 AM – 2 PM",
         "Overhead tank cleaning is scheduled. Please store water in advance. — Committee"),
        (admin, admin_flat, True, "Annual General Body Meeting – save the date",
         "The AGM will be held in the clubhouse. Agenda will be shared one week before."),
        (neighbours[0], nb_flats[0], False, "Flat available for rent in E block, 1st floor",
         "2BHK, 881 sq ft, east facing corner. Rent 25k, maintenance 2k. Contact me directly."),
        (neighbours[1], nb_flats[1], False, "Lost and found: a blue water bottle near the play area",
         "Found yesterday evening. It's with security at the main gate."),
        (neighbours[2], nb_flats[2], False, "Home-made snacks for the festive season",
         "Taking orders for murukku and laddu. Doorstep delivery inside the society."),
        (resident, my_flat, False, "Anyone interested in a weekend badminton group?",
         "Thinking of Saturday and Sunday 7 AM. Reply here if you'd like to join."),
    ]
    for i, (u, f, notice, title, body) in enumerate(posts):
        p = Post(society_id=s.id, user_id=u.id, flat_id=f.id, is_notice=notice, title=title, body=body,
                 status="Approved", created_at=now - timedelta(days=i, hours=i * 3))
        db.session.add(p)
        db.session.flush()
        if i == 5:
            db.session.add(PostComment(post_id=p.id, user_id=neighbours[3].id, body="Count me in!"))
    db.session.add(Post(society_id=s.id, user_id=neighbours[4].id, flat_id=nb_flats[4].id, status="Pending",
                        title="Request: more benches near the jogging track",
                        body="Elderly residents need places to rest during walks."))

    # ---- Polls
    poll_data = [
        ("Should the clubhouse remain open on public holidays?", ["Yes", "No", "Only half day"], 100, None),
        ("Should we have common gym timings for all residents?", ["Yes", "No"], 113, None),
        ("Do you agree the by-laws draft needs revision before final approval?", ["Agree", "Disagree", "Need more info"], 136, None),
        ("Upcoming food truck arrangement – which day works best?", ["Friday", "Saturday", "Sunday"], 440, 437),
    ]
    voters = neighbours + [admin]
    for q, opts, ago, exp_ago in poll_data:
        poll = Poll(society_id=s.id, question=q, created_by=rnd.choice(neighbours).id, created_at=now - timedelta(days=ago),
                    expires_at=(now - timedelta(days=exp_ago)) if exp_ago else None)
        poll.options = [PollOption(text=o) for o in opts]
        db.session.add(poll)
        db.session.flush()
        for v in rnd.sample(voters, rnd.randint(4, len(voters))):
            db.session.add(PollVote(poll_id=poll.id, option_id=rnd.choice(poll.options).id, user_id=v.id))

    # ---- Meetings
    db.session.add_all([
        Meeting(society_id=s.id, title="Board game meetup", venue="Clubhouse – Indoor games", status="Approved",
                description="Ticket to Ride, Azul and more. Family-friendly, 12+ recommended. Bring a friend!",
                starts_at=now - timedelta(days=207), created_by=neighbours[5].id),
        Meeting(society_id=s.id, title="Property tax – help desk by panchayat office", venue="Association office",
                status="Approved", starts_at=now - timedelta(days=635), created_by=admin.id,
                description="Send the filled property tax form with sale deed copies to get a payment link."),
        Meeting(society_id=s.id, title="Christmas & New Year celebration planning", venue="Party hall",
                status="Approved", starts_at=now + timedelta(days=2, hours=3), created_by=admin.id,
                description="Volunteers needed for decoration, food and kids' games."),
        Meeting(society_id=s.id, title="Monthly committee meeting", venue="Association office", status="Approved",
                starts_at=now + timedelta(days=12), created_by=admin.id, description="Open to all owners."),
        Meeting(society_id=s.id, title="Yoga session on the terrace", venue="A block terrace", status="Pending",
                starts_at=now + timedelta(days=6), created_by=neighbours[6].id, description="Free, 6:30 AM."),
    ])

    # ---- Elections & surveys
    e = Election(society_id=s.id, kind="survey", title="Resident satisfaction survey 2026",
                 description="Help the committee prioritise next year's budget.",
                 starts_at=now - timedelta(days=2), ends_at=now + timedelta(days=10), created_by=admin.id)
    e.questions = [
        ElectionQuestion(text="How satisfied are you with security?",
                         options=[ElectionOption(text=t) for t in ["Very satisfied", "Satisfied", "Not satisfied"]]),
        ElectionQuestion(text="What should we upgrade first?",
                         options=[ElectionOption(text=t) for t in ["CCTV", "Kids' play area", "Gym equipment", "Garden"]]),
    ]
    e2 = Election(society_id=s.id, kind="election", title="Association secretary election 2025",
                  starts_at=now - timedelta(days=400), ends_at=now - timedelta(days=390), created_by=admin.id)
    e2.questions = [ElectionQuestion(text="Secretary", options=[ElectionOption(text="Priya Raman"),
                                                                ElectionOption(text="Suresh Babu")])]
    db.session.add_all([e, e2])

    # ---- Bookings
    db.session.add(Booking(society_id=s.id, amenity_id=am[3].id, flat_id=nb_flats[3].id, user_id=neighbours[3].id,
                           day=today + timedelta(days=1), start_hour=7, status="Confirmed"))
    db.session.add(Booking(society_id=s.id, amenity_id=am[4].id, flat_id=nb_flats[1].id, user_id=neighbours[1].id,
                           day=today + timedelta(days=5), start_hour=17, status="Pending", note="Birthday party"))

    # ---- Visitors
    db.session.add_all([
        Visitor(society_id=s.id, flat_id=my_flat.id, name="Swiggy delivery", kind="Delivery", status="Exited",
                created_at=now - timedelta(hours=5), entry_at=now - timedelta(hours=5), exit_at=now - timedelta(hours=4.8),
                logged_by=guard.id),
        Visitor(society_id=s.id, flat_id=my_flat.id, name="Selvi (house help)", kind="Service / Daily help",
                status="Inside", created_at=now - timedelta(hours=2), entry_at=now - timedelta(hours=2), logged_by=guard.id),
        Visitor(society_id=s.id, flat_id=my_flat.id, name="Amazon courier", phone="9888800000", kind="Delivery",
                status="Waiting", created_at=now - timedelta(minutes=3), logged_by=guard.id),
        Visitor(society_id=s.id, flat_id=nb_flats[0].id, name="Uber – TN09 AB 1234", kind="Cab", vehicle="TN09AB1234",
                status="Approved", created_at=now - timedelta(minutes=8), logged_by=guard.id),
        Visitor(society_id=s.id, flat_id=my_flat.id, name="Ramesh (cousin)", kind="Guest", status="Expected",
                passcode="482913", expected_on=today, logged_by=resident.id),
    ])

    # ---- Documents (metadata only; no files in the demo)
    fo = Folder(society_id=s.id, scope="society", name="By-laws & policies")
    db.session.add(fo)
    db.session.flush()
    import os
    from flask import current_app
    text = b"Clubhouse rules\n1. Open 6 AM - 10 PM.\n2. Children under 12 with an adult.\n3. Book via the app.\n"
    with open(os.path.join(current_app.config["UPLOAD_FOLDER"], "demo_clubhouse_rules.txt"), "wb") as fh:
        fh.write(text)
    db.session.add(Document(society_id=s.id, scope="society", owner_id=admin.id, folder_id=None,
                            title="Clubhouse usage rules", filename="clubhouse_rules.txt",
                            stored_name="demo_clubhouse_rules.txt", size=len(text)))

    db.session.commit()
