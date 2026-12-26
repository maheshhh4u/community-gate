import csv
import io
import json
import secrets
from datetime import date
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, Response
from flask_login import login_required, current_user
from ..extensions import db
from ..models import (Society, Block, Flat, User, Membership, Invoice, Payment, Amenity, Post, Meeting,
                      Ticket, Visitor, Document, Folder, NOMAIL_DOMAIN, normalize_phone,
                      Booking)
from ..helpers import _sorted_flats, _natural, sid, get_scoped, role_required, notify, flat_user_ids
from .payments import settle, receipt_no

bp = Blueprint("admin", __name__, url_prefix="/admin")

ROLES = ["owner", "tenant", "admin", "guard"]


@bp.before_request
@login_required
@role_required("admin")
def guard():
    pass


# ---------------- Residents & flats ----------------
def _get_or_create_flat(block_name, number):
    block_name, number = block_name.strip(), number.strip()
    blk = Block.query.filter_by(society_id=sid(), name=block_name).first()
    if not blk:
        blk = Block(society_id=sid(), name=block_name)
        db.session.add(blk)
        db.session.flush()
    flat = Flat.query.filter_by(society_id=sid(), block_id=blk.id, number=number).first()
    if not flat:
        flat = Flat(society_id=sid(), block_id=blk.id, number=number)
        db.session.add(flat)
        db.session.flush()
    return flat


def _temp_password():
    """Easy-to-read temporary password, e.g. 'Gate-7kq4m2' (no 0/O or 1/l confusion)."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "Gate-" + "".join(secrets.choice(alphabet) for _ in range(6))


def _cred(user, password):
    return {"name": user.name, "email": user.display_email, "phone": user.phone or "",
            "mobile": normalize_phone(user.phone), "password": password}


def _find_existing_user(email, phone):
    if email:
        return User.query.filter(db.func.lower(User.email) == email).first()
    digits = normalize_phone(phone)
    if digits:
        u = User.query.filter(db.func.lower(User.email) == f"{digits}@{NOMAIL_DOMAIN}").first()
        if u:
            return u
        for u in User.query.filter(User.phone.isnot(None)).all():
            if normalize_phone(u.phone) == digits:
                return u
    return None


def _add_member(name, email, phone, role, flat):
    """Adds a person to a flat. Email is optional: without it they sign in with their mobile number.
    Returns (membership, temp_password or None, error)."""
    email = (email or "").strip().lower()
    phone = (phone or "").strip()
    name = (name or "").strip()
    if not name or role not in ROLES:
        return None, None, "Name and a valid role are required."
    if not email and len(normalize_phone(phone)) < 6:
        return None, None, f"{name}: needs an email or a mobile number to sign in."
    user = _find_existing_user(email, phone)
    temp = None
    if not user:
        temp = _temp_password()
        user = User(name=name, email=email or f"{normalize_phone(phone)}@{NOMAIL_DOMAIN}", phone=phone,
                    must_change_password=True)
        user.set_password(temp)
        db.session.add(user)
        db.session.flush()
    elif not user.memberships:
        # account left over from an earlier removal: treat as new and issue fresh sign-in details
        temp = _temp_password()
        user.name, user.phone = name, phone or user.phone
        user.set_password(temp)
        user.must_change_password = True
    exists = Membership.query.filter_by(user_id=user.id, society_id=sid(),
                                        flat_id=flat.id if flat else None, role=role).first()
    if exists:
        return None, None, f"{name} is already {role} of {flat.label if flat else 'the society'}."
    ms = Membership(user=user, society_id=sid(), flat=flat, role=role)
    db.session.add(ms)
    return ms, temp, None


def _my_membership(mid):
    ms = db.session.get(Membership, mid)
    if not ms or ms.society_id != sid():
        abort(404)
    return ms


def _remove_members_of(flat):
    """Remove everyone from a flat except the signed-in admin. Returns how many were removed."""
    n = 0
    for ms in Membership.query.filter_by(flat_id=flat.id, society_id=sid()).all():
        if ms.user_id == current_user.id:
            continue
        db.session.delete(ms)
        n += 1
    return n


def _delete_flat(flat):
    """Delete a flat and everything that belongs only to it (bills, bookings, visitors, tickets)."""
    if Membership.query.filter_by(flat_id=flat.id, user_id=current_user.id).first():
        return False
    _remove_members_of(flat)
    Payment.query.filter_by(flat_id=flat.id).delete()
    for model in (Invoice, Booking, Visitor):
        model.query.filter_by(flat_id=flat.id).delete()
    for t in Ticket.query.filter_by(flat_id=flat.id).all():
        db.session.delete(t)
    Post.query.filter_by(flat_id=flat.id).update({"flat_id": None})
    Document.query.filter_by(society_id=sid(), scope="flat", flat_id=flat.id).delete()
    Folder.query.filter_by(society_id=sid(), scope="flat", flat_id=flat.id).delete()
    db.session.delete(flat)
    return True


# ---------------- CSV import with preview ----------------
def _parse_csv(raw):
    reader = csv.DictReader(io.StringIO(raw))
    rows = []
    for i, row in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        r = {"line": i, "block": row.get("block", ""), "flat": row.get("flat", ""), "area": row.get("area_sqft", ""),
             "name": row.get("name", ""), "email": row.get("email", "").lower(), "phone": row.get("phone", ""),
             "role": (row.get("role", "") or "owner").lower(), "error": "", "conflict": ""}
        if not any([r["flat"], r["name"], r["email"], r["phone"]]):
            continue  # blank line
        if r["role"] not in ROLES:
            r["error"] = f"Unknown role '{r['role']}'"
        elif r["role"] != "guard" and not r["flat"]:
            r["error"] = "Flat number missing"
        elif not r["name"]:
            r["error"] = "Name missing (only the flat will be created)" if r["flat"] else "Name missing"
        elif not r["email"] and len(normalize_phone(r["phone"])) < 6:
            r["error"] = "Needs an email or a mobile number"
        if not r["error"] and r["role"] != "guard":
            blk = Block.query.filter_by(society_id=sid(), name=r["block"]).first()
            flat = Flat.query.filter_by(society_id=sid(), block_id=blk.id, number=r["flat"]).first() if blk else None
            if flat:
                names = [ms.user.name for ms in Membership.query.filter_by(flat_id=flat.id).all()]
                if names:
                    r["conflict"] = ", ".join(names)
        rows.append(r)
    return rows


def _apply_import(rows, decisions):
    added, skipped, replaced, problems, creds = 0, 0, 0, [], []
    for idx, r in enumerate(rows):
        decision = decisions.get(str(idx), "add")
        if r["error"]:
            if r["flat"] and r["role"] != "guard" and r["error"].startswith("Name missing"):
                _get_or_create_flat(r["block"], r["flat"])
            skipped += 1
            continue
        if r["conflict"] and decision == "skip":
            skipped += 1
            continue
        flat = None
        if r["role"] != "guard":
            flat = _get_or_create_flat(r["block"], r["flat"])
            if r["area"].isdigit():
                flat.area_sqft = int(r["area"])
            if r["conflict"] and decision == "overwrite":
                replaced += _remove_members_of(flat)
                db.session.flush()
        ms, temp, err = _add_member(r["name"], r["email"], r["phone"], r["role"], flat)
        if err:
            problems.append(f"line {r['line']}: {err}")
            continue
        added += 1
        if temp:
            creds.append(_cred(ms.user, temp))
    db.session.commit()
    return added, skipped, replaced, problems, creds


@bp.route("/residents", methods=["GET", "POST"])
def residents():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            role = request.form.get("role")
            flat = None
            if role != "guard":
                if not request.form.get("number", "").strip():
                    flash("Flat number is required for residents.", "error")
                    return redirect(url_for("admin.residents"))
                flat = _get_or_create_flat(request.form.get("block", ""), request.form["number"])
            ms, temp, err = _add_member(request.form.get("name", ""), request.form.get("email", ""),
                                        request.form.get("phone", ""), role, flat)
            if err:
                flash(err, "error")
                db.session.rollback()
            else:
                db.session.commit()
                if temp:
                    return render_template("admin/credentials.html", creds=[_cred(ms.user, temp)],
                                           title=f"{ms.user.name} added")
                flash(f"{ms.user.name} already had an account, so it was linked to "
                      f"{ms.flat.label if ms.flat else 'the society'}. They sign in with their existing password.", "success")
        elif action == "edit_member":
            ms = _my_membership(request.form.get("membership_id", type=int))
            user = ms.user
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            name = request.form.get("name", "").strip()
            role = request.form.get("role", ms.role)
            if not name or role not in ROLES:
                flash("Name and role are required.", "error")
                return redirect(url_for("admin.residents"))
            if not email and len(normalize_phone(phone)) < 6:
                flash("Give either an email or a mobile number, so they can sign in.", "error")
                return redirect(url_for("admin.residents"))
            new_email = email or f"{normalize_phone(phone)}@{NOMAIL_DOMAIN}"
            clash = User.query.filter(db.func.lower(User.email) == new_email, User.id != user.id).first()
            if clash:
                flash(f"{email or phone} is already used by another account ({clash.name}).", "error")
                return redirect(url_for("admin.residents"))
            if ms.user_id == current_user.id and role != "admin":
                flash("You can't remove your own admin role. Ask another admin to do it.", "error")
                return redirect(url_for("admin.residents"))
            user.name, user.email, user.phone = name, new_email, phone
            ms.role = role
            if role == "guard":
                ms.flat_id = None
            elif request.form.get("number", "").strip():
                ms.flat_id = _get_or_create_flat(request.form.get("block", ""), request.form["number"]).id
            elif ms.flat_id is None:
                flash("Residents need a flat number.", "error")
                db.session.rollback()
                return redirect(url_for("admin.residents"))
            db.session.commit()
            flash(f"Saved changes for {user.name}.", "success")
        elif action == "reset_password":
            ms = _my_membership(request.form.get("membership_id", type=int))
            temp = _temp_password()
            ms.user.set_password(temp)
            ms.user.must_change_password = True
            db.session.commit()
            return render_template("admin/credentials.html", creds=[_cred(ms.user, temp)],
                                   title=f"New password for {ms.user.name}")
        elif action == "import":
            f = request.files.get("csv")
            if not f or not f.filename:
                flash("Choose a CSV file.", "error")
                return redirect(url_for("admin.residents"))
            raw = f.read()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp1252", errors="replace")  # Excel "CSV" saved in Windows encoding
            rows = _parse_csv(text)
            if not rows:
                flash("No rows found in that file. Check it has the header line: block,flat,area_sqft,name,email,phone,role", "error")
                return redirect(url_for("admin.residents"))
            return render_template("admin/import_preview.html", rows=rows, rows_json=json.dumps(rows),
                                   n_conflicts=sum(1 for r in rows if r["conflict"] and not r["error"]),
                                   n_errors=sum(1 for r in rows if r["error"]))
        elif action == "import_confirm":
            rows = json.loads(request.form.get("rows", "[]"))
            decisions = {k[2:]: v for k, v in request.form.items() if k.startswith("d_")}
            added, skipped, replaced, problems, creds = _apply_import(rows, decisions)
            msg = f"Import finished: {added} added, {skipped} skipped" + (f", {replaced} old member(s) replaced" if replaced else "") + "."
            if problems:
                msg += " Problems: " + "; ".join(problems[:5])
            flash(msg, "error" if problems else "success")
            if creds:
                return render_template("admin/credentials.html", creds=creds, title=f"{len(creds)} new sign-ins")
        elif action == "remove":
            ms = db.session.get(Membership, request.form.get("membership_id", type=int))
            if ms and ms.society_id == sid() and ms.user_id != current_user.id:
                db.session.delete(ms)
                db.session.commit()
                flash("Member removed from the flat.", "success")
        elif action == "flat":
            if not request.form.get("number", "").strip():
                flash("Flat number is required.", "error")
                return redirect(url_for("admin.residents"))
            flat = _get_or_create_flat(request.form.get("block", ""), request.form.get("number", ""))
            flat.area_sqft = request.form.get("area_sqft", type=int) or flat.area_sqft
            db.session.commit()
            flash(f"Flat {flat.label} saved.", "success")
        elif action == "edit_flat":
            flat = get_scoped(Flat, request.form.get("flat_id", type=int))
            bname = request.form.get("block", "").strip()
            number = request.form.get("number", "").strip()
            if not number:
                flash("Flat number is required.", "error")
                return redirect(url_for("admin.residents"))
            blk = Block.query.filter_by(society_id=sid(), name=bname).first()
            if not blk:
                blk = Block(society_id=sid(), name=bname)
                db.session.add(blk)
                db.session.flush()
            dup = Flat.query.filter(Flat.society_id == sid(), Flat.block_id == blk.id, Flat.number == number,
                                    Flat.id != flat.id).first()
            if dup:
                flash(f"Flat {dup.label} already exists.", "error")
                db.session.rollback()
                return redirect(url_for("admin.residents"))
            flat.block_id, flat.number = blk.id, number
            flat.area_sqft = request.form.get("area_sqft", type=int) or 0
            flat.deposit = request.form.get("deposit", type=float) or 0
            db.session.commit()
            db.session.refresh(flat)
            flash(f"Flat {flat.label} updated.", "success")
        elif action in ("delete_flats", "clear_members"):
            ids = request.form.getlist("flat_ids", type=int)
            flats = [f for f in Flat.query.filter(Flat.id.in_(ids)).all() if f.society_id == sid()] if ids else []
            if not flats:
                flash("Tick at least one flat first.", "error")
                return redirect(url_for("admin.residents"))
            if action == "clear_members":
                n = sum(_remove_members_of(f) for f in flats)
                db.session.commit()
                flash(f"Removed {n} member(s) from {len(flats)} flat(s). The flats and their bills are kept.", "success")
            else:
                done = [f.label for f in flats if _delete_flat(f)]
                db.session.commit()
                kept = len(flats) - len(done)
                flash(f"Deleted {len(done)} flat(s)." + (f" {kept} skipped because it's your own flat." if kept else ""), "success")
        return redirect(url_for("admin.residents", q=request.args.get("q") or None))

    q = request.args.get("q", "").strip()
    flats = _sorted_flats(sid())
    members = Membership.query.filter_by(society_id=sid()).all()
    by_flat = {}
    for ms in members:
        by_flat.setdefault(ms.flat_id, []).append(ms)
    if q:
        ql = q.lower()
        qd = normalize_phone(q)
        flats = [f for f in flats if ql in f.label.lower()
                 or any(ql in ms.user.name.lower() or ql in ms.user.display_email.lower()
                        or (qd and qd in normalize_phone(ms.user.phone)) for ms in by_flat.get(f.id, []))]
    staff = [ms for ms in members if ms.flat_id is None]
    return render_template("admin/residents.html", flats=flats, by_flat=by_flat, staff=staff, roles=ROLES, q=q)


@bp.route("/residents/template.csv")
def residents_template():
    data = ("block,flat,area_sqft,name,email,phone,role\n"
            ",101,1150,Asha Rao,,9876500001,owner\n"
            ",102,1050,Ravi Kumar,ravi@example.com,9876500002,tenant\n")
    return Response(data, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=residents_template.csv"})


# ---------------- Billing ----------------
@bp.route("/billing", methods=["GET", "POST"])
def billing():
    if request.method == "POST":
        action = request.form.get("action")
        title = request.form.get("title", "").strip()
        try:
            due = date.fromisoformat(request.form.get("due_on", ""))
        except ValueError:
            due = None
        if action == "bulk":
            mode = request.form.get("mode", "fixed")
            rate = request.form.get("rate", type=float) or 0
            block_id = request.form.get("block_id", type=int)
            if not title or not due or rate <= 0:
                flash("Title, due date and a positive amount are required.", "error")
                return redirect(url_for("admin.billing"))
            q = Flat.query.filter_by(society_id=sid())
            if block_id:
                q = q.filter_by(block_id=block_id)
            n = 0
            for flat in q.all():
                amount = rate * flat.area_sqft if mode == "sqft" else rate
                if amount <= 0:
                    continue
                db.session.add(Invoice(society_id=sid(), flat_id=flat.id, title=title, amount=round(amount, 2),
                                       due_on=due))
                notify(flat_user_ids(flat.id), f"New invoice: {title} (₹{amount:,.2f})", url_for("payments.dues"))
                n += 1
            db.session.commit()
            flash(f"Generated {n} invoice(s).", "success")
        elif action == "single":
            flat = get_scoped(Flat, request.form.get("flat_id", type=int))
            amount = request.form.get("amount", type=float) or 0
            if not title or not due or amount <= 0:
                flash("Title, due date and amount are required.", "error")
            else:
                db.session.add(Invoice(society_id=sid(), flat_id=flat.id, title=title, amount=amount, due_on=due))
                notify(flat_user_ids(flat.id), f"New invoice: {title} (₹{amount:,.2f})", url_for("payments.dues"))
                db.session.commit()
                flash("Invoice added.", "success")
        elif action == "delete":
            inv = get_scoped(Invoice, request.form.get("invoice_id", type=int))
            if inv.status == "Unpaid":
                db.session.delete(inv)
                db.session.commit()
                flash("Invoice deleted.", "success")
        return redirect(url_for("admin.billing"))
    status = request.args.get("status", "Unpaid")
    q = Invoice.query.filter_by(society_id=sid())
    if status == "Overdue":
        q = q.filter(Invoice.status != "Paid", Invoice.due_on < date.today())
    elif status != "All":
        q = q.filter_by(status=status)
    page = q.order_by(Invoice.due_on.desc(), Invoice.id.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    blocks = Block.query.filter_by(society_id=sid()).order_by(Block.name).all()
    flats = _sorted_flats(sid())
    unpaid = Invoice.query.filter(Invoice.society_id == sid(), Invoice.status != "Paid").all()
    defaulters = {}
    for i in unpaid:
        if i.is_overdue:
            defaulters[i.flat] = defaulters.get(i.flat, 0) + i.amount
    return render_template("admin/billing.html", page=page, status=status, blocks=blocks, flats=flats,
                           defaulters=sorted(defaulters.items(), key=lambda x: -x[1])[:10])


# ---------------- Overdue dues (defaulters) ----------------
AGE_BUCKETS = [("0–30 days", 0, 30), ("31–60 days", 31, 60), ("61–90 days", 61, 90), ("90+ days", 91, 10 ** 6)]


def _overdue_rows():
    today = date.today()
    invs = (Invoice.query.filter(Invoice.society_id == sid(), Invoice.status != "Paid", Invoice.due_on < today)
            .order_by(Invoice.due_on).all())
    by_flat = {}
    for i in invs:
        r = by_flat.setdefault(i.flat_id, {"flat": i.flat, "amount": 0.0, "count": 0, "oldest": i.due_on,
                                           "pending": 0.0, "invoices": [], "buckets": [0.0] * len(AGE_BUCKETS)})
        days = (today - i.due_on).days
        r["amount"] += i.amount
        r["count"] += 1
        r["oldest"] = min(r["oldest"], i.due_on)
        if i.status == "Pending Verification":
            r["pending"] += i.amount
        r["invoices"].append({"title": i.title, "amount": i.amount, "due": i.due_on, "days": days, "status": i.status})
        for k, (_, lo, hi) in enumerate(AGE_BUCKETS):
            if lo <= days <= hi:
                r["buckets"][k] += i.amount
    rows = []
    for fid, r in by_flat.items():
        r["days"] = (today - r["oldest"]).days
        r["people"] = [ms.user for ms in Membership.query.filter_by(flat_id=fid).all() if ms.role in ("owner", "tenant", "admin")]
        rows.append(r)
    return rows


@bp.route("/defaulters")
def defaulters():
    rows = _overdue_rows()
    sort = request.args.get("sort", "days")
    if sort == "amount":
        rows.sort(key=lambda r: -r["amount"])
    elif sort == "flat":
        rows.sort(key=lambda r: _natural(r["flat"].label))
    else:
        rows.sort(key=lambda r: (-r["days"], -r["amount"]))
    if request.args.get("format") == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Flat", "Residents", "Mobile", "Overdue amount", "Invoices", "Overdue since", "Days overdue"]
                   + [b[0] for b in AGE_BUCKETS] + ["Awaiting verification"])
        for r in rows:
            w.writerow([r["flat"].label, "; ".join(u.name for u in r["people"]), "; ".join(u.phone or "" for u in r["people"]),
                        f"{r['amount']:.2f}", r["count"], r["oldest"].isoformat(), r["days"]]
                       + [f"{b:.2f}" for b in r["buckets"]] + [f"{r['pending']:.2f}"])
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=overdue_dues_{date.today().isoformat()}.csv"})
    totals = {"amount": sum(r["amount"] for r in rows), "flats": len(rows),
              "buckets": [sum(r["buckets"][k] for r in rows) for k in range(len(AGE_BUCKETS))],
              "pending": sum(r["pending"] for r in rows)}
    return render_template("admin/defaulters.html", rows=rows, totals=totals, buckets=AGE_BUCKETS, sort=sort,
                           society=db.session.get(Society, sid()))


# ---------------- Payment verification ----------------
@bp.route("/payments", methods=["GET", "POST"])
def payments():
    if request.method == "POST":
        action = request.form.get("action")
        if action in ("verify", "reject"):
            p = get_scoped(Payment, request.form.get("payment_id", type=int))
            if p.status == "Pending":
                if action == "verify":
                    settle(p.invoice, p)
                    notify(flat_user_ids(p.flat_id), f"Payment of ₹{p.amount:,.2f} verified. Receipt {p.receipt_no}.",
                           url_for("payments.receipt", payment_id=p.id))
                else:
                    p.status = "Rejected"
                    if p.invoice and p.invoice.status == "Pending Verification":
                        p.invoice.status = "Unpaid"
                    notify(flat_user_ids(p.flat_id), f"Payment of ₹{p.amount:,.2f} could not be verified.",
                           url_for("payments.receipts"))
                db.session.commit()
                flash(f"Payment {action == 'verify' and 'verified' or 'rejected'}.", "success")
        elif action == "record":
            inv = get_scoped(Invoice, request.form.get("invoice_id", type=int))
            if inv.status != "Paid":
                p = Payment(society_id=sid(), flat_id=inv.flat_id, invoice_id=inv.id, amount=inv.amount,
                            method=request.form.get("method", "Cash"),
                            reference=request.form.get("reference", "")[:80], created_by=current_user.id)
                db.session.add(p)
                db.session.flush()
                settle(inv, p)
                db.session.commit()
                flash(f"Recorded. Receipt {p.receipt_no}.", "success")
        elif action == "advance":
            flat = get_scoped(Flat, request.form.get("flat_id", type=int))
            amt = request.form.get("amount", type=float) or 0
            if amt > 0:
                flat.advance_balance += amt
                p = Payment(society_id=sid(), flat_id=flat.id, amount=amt, method=request.form.get("method", "Cash"),
                            reference="Advance deposit", created_by=current_user.id)
                db.session.add(p)
                db.session.flush()
                p.status, p.receipt_no = "Verified", receipt_no(p)
                db.session.commit()
                flash(f"Advance of ₹{amt:,.2f} added to {flat.label}.", "success")
        return redirect(url_for("admin.payments"))
    pending = Payment.query.filter_by(society_id=sid(), status="Pending").order_by(Payment.created_at).all()
    recent = (Payment.query.filter(Payment.society_id == sid(), Payment.status != "Pending")
              .order_by(Payment.created_at.desc()).limit(30).all())
    unpaid = (Invoice.query.filter_by(society_id=sid(), status="Unpaid").order_by(Invoice.due_on).all())
    flats = _sorted_flats(sid())
    return render_template("admin/payments.html", pending=pending, recent=recent, unpaid=unpaid, flats=flats)


# ---------------- Amenity setup ----------------
@bp.route("/amenities", methods=["GET", "POST"])
def amenities():
    if request.method == "POST":
        aid = request.form.get("amenity_id", type=int)
        a = get_scoped(Amenity, aid) if aid else Amenity(society_id=sid())
        if request.form.get("action") == "toggle":
            a.is_active = not a.is_active
        else:
            a.name = request.form.get("name", "").strip() or a.name
            if not a.name:
                flash("Name is required.", "error")
                return redirect(url_for("admin.amenities"))
            a.description = request.form.get("description", "")
            a.icon = request.form.get("icon", "star")
            a.capacity = max(1, request.form.get("capacity", 1, type=int))
            a.open_hour = min(23, max(0, request.form.get("open_hour", 6, type=int)))
            a.close_hour = min(24, max(a.open_hour + 1, request.form.get("close_hour", 22, type=int)))
            a.slot_minutes = max(15, request.form.get("slot_minutes", 60, type=int))
            a.fee = request.form.get("fee", 0, type=float)
            a.requires_approval = bool(request.form.get("requires_approval"))
            db.session.add(a)
        db.session.commit()
        flash("Amenity saved.", "success")
        return redirect(url_for("admin.amenities"))
    items = Amenity.query.filter_by(society_id=sid()).order_by(Amenity.name).all()
    upcoming = (Booking.query.filter(Booking.society_id == sid(), Booking.day >= date.today(),
                                     Booking.status.in_(["Confirmed", "Pending"]))
                .order_by(Booking.day, Booking.start_hour).limit(40).all())
    return render_template("admin/amenities.html", items=items, upcoming=upcoming)


# ---------------- Approvals ----------------
@bp.route("/approvals", methods=["GET", "POST"])
def approvals():
    if request.method == "POST":
        kind = request.form.get("kind")
        ok = request.form.get("decision") == "approve"
        model = {"post": Post, "meeting": Meeting, "booking": Booking}.get(kind)
        if not model:
            abort(400)
        obj = get_scoped(model, request.form.get("id", type=int))
        if obj.status == "Pending":
            obj.status = ("Confirmed" if kind == "booking" else "Approved") if ok else "Rejected"
            owner = getattr(obj, "user_id", None) or getattr(obj, "created_by", None)
            label = {"post": "post", "meeting": "event", "booking": "booking"}[kind]
            if owner:
                notify([owner], f"Your {label} was {'approved' if ok else 'rejected'}.")
            db.session.commit()
            flash(f"{label.capitalize()} {'approved' if ok else 'rejected'}.", "success")
        return redirect(url_for("admin.approvals"))
    s = sid()
    return render_template("admin/approvals.html",
                           posts=Post.query.filter_by(society_id=s, status="Pending").all(),
                           meetings=Meeting.query.filter_by(society_id=s, status="Pending").all(),
                           bookings=Booking.query.filter_by(society_id=s, status="Pending").all())


# ---------------- Settings ----------------
@bp.route("/settings", methods=["GET", "POST"])
def settings():
    society = db.session.get(Society, sid())
    if request.method == "POST":
        society.name = request.form.get("name", society.name).strip() or society.name
        society.city = request.form.get("city", "").strip()
        society.block_amenities_for_defaulters = bool(request.form.get("block_amenities_for_defaulters"))
        society.posts_need_approval = bool(request.form.get("posts_need_approval"))
        db.session.commit()
        flash("Settings saved.", "success")
        return redirect(url_for("admin.settings"))
    return render_template("admin/settings.html", society=society)
