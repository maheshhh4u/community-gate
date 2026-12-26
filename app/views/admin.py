import csv
import io
import secrets
from datetime import date
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, Response
from flask_login import login_required, current_user
from ..extensions import db
from ..models import (Society, Block, Flat, User, Membership, Invoice, Payment, Amenity, Post, Meeting,
                      Booking)
from ..helpers import sid, get_scoped, role_required, notify, flat_user_ids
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
    return {"name": user.name, "email": user.email, "phone": user.phone or "", "password": password}


def _add_member(name, email, phone, role, flat):
    """Returns (membership, temp_password or None, error)."""
    email = email.strip().lower()
    if not email or not name.strip() or role not in ROLES:
        return None, None, "Name, email and a valid role are required."
    user = User.query.filter(db.func.lower(User.email) == email).first()
    temp = None
    if not user:
        temp = _temp_password()
        user = User(name=name.strip(), email=email, phone=phone.strip(), must_change_password=True)
        user.set_password(temp)
        db.session.add(user)
        db.session.flush()
    exists = Membership.query.filter_by(user_id=user.id, society_id=sid(),
                                        flat_id=flat.id if flat else None, role=role).first()
    if exists:
        return None, None, f"{email} already has that role."
    ms = Membership(user=user, society_id=sid(), flat=flat, role=role)
    db.session.add(ms)
    return ms, temp, None


def _my_membership(mid):
    ms = db.session.get(Membership, mid)
    if not ms or ms.society_id != sid():
        abort(404)
    return ms


@bp.route("/residents", methods=["GET", "POST"])
def residents():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            role = request.form.get("role")
            flat = None
            if role != "guard":
                if not request.form.get("block") or not request.form.get("number"):
                    flash("Block and flat number are required for residents.", "error")
                    return redirect(url_for("admin.residents"))
                flat = _get_or_create_flat(request.form["block"], request.form["number"])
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
            name = request.form.get("name", "").strip()
            role = request.form.get("role", ms.role)
            if not name or not email or role not in ROLES:
                flash("Name, email and role are required.", "error")
                return redirect(url_for("admin.residents"))
            clash = User.query.filter(db.func.lower(User.email) == email, User.id != user.id).first()
            if clash:
                flash(f"{email} is already used by another account.", "error")
                return redirect(url_for("admin.residents"))
            if ms.user_id == current_user.id and role != "admin":
                flash("You can't remove your own admin role. Ask another admin to do it.", "error")
                return redirect(url_for("admin.residents"))
            user.name, user.email, user.phone = name, email, request.form.get("phone", "").strip()
            ms.role = role
            if role == "guard":
                ms.flat_id = None
            elif request.form.get("block") and request.form.get("number"):
                ms.flat_id = _get_or_create_flat(request.form["block"], request.form["number"]).id
            elif ms.flat_id is None:
                flash("Residents need a block and flat number.", "error")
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
            if not f:
                flash("Choose a CSV file.", "error")
                return redirect(url_for("admin.residents"))
            reader = csv.DictReader(io.StringIO(f.read().decode("utf-8-sig")))
            added, errors, creds = 0, [], []
            for i, row in enumerate(reader, start=2):
                row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                role = row.get("role", "owner").lower() or "owner"
                flat = None
                if role != "guard":
                    if not row.get("block") or not row.get("flat"):
                        errors.append(f"row {i}: block/flat missing")
                        continue
                    flat = _get_or_create_flat(row["block"], row["flat"])
                    if row.get("area_sqft", "").isdigit():
                        flat.area_sqft = int(row["area_sqft"])
                if not row.get("email"):
                    continue
                ms, temp, err = _add_member(row.get("name", ""), row.get("email", ""), row.get("phone", ""), role, flat)
                if err:
                    errors.append(f"row {i}: {err}")
                else:
                    added += 1
                    if temp:
                        creds.append(_cred(ms.user, temp))
            db.session.commit()
            flash(f"Imported {added} member(s)." + (f" Issues: {'; '.join(errors[:5])}" if errors else ""),
                  "success" if not errors else "error")
            if creds:
                return render_template("admin/credentials.html", creds=creds, title=f"{len(creds)} new accounts")
        elif action == "remove":
            ms = db.session.get(Membership, request.form.get("membership_id", type=int))
            if ms and ms.society_id == sid() and ms.user_id != current_user.id:
                db.session.delete(ms)
                db.session.commit()
                flash("Member removed from the flat.", "success")
        elif action == "flat":
            flat = _get_or_create_flat(request.form.get("block", ""), request.form.get("number", ""))
            flat.area_sqft = request.form.get("area_sqft", type=int) or flat.area_sqft
            db.session.commit()
            flash(f"Flat {flat.label} saved.", "success")
        elif action == "edit_flat":
            flat = get_scoped(Flat, request.form.get("flat_id", type=int))
            bname = request.form.get("block", "").strip()
            number = request.form.get("number", "").strip()
            if not bname or not number:
                flash("Block and flat number are required.", "error")
                return redirect(url_for("admin.residents"))
            blk = Block.query.filter_by(society_id=sid(), name=bname).first()
            if not blk:
                blk = Block(society_id=sid(), name=bname)
                db.session.add(blk)
                db.session.flush()
            dup = Flat.query.filter(Flat.society_id == sid(), Flat.block_id == blk.id, Flat.number == number,
                                    Flat.id != flat.id).first()
            if dup:
                flash(f"Flat {bname}-{number} already exists.", "error")
                db.session.rollback()
                return redirect(url_for("admin.residents"))
            flat.block_id, flat.number = blk.id, number
            flat.area_sqft = request.form.get("area_sqft", type=int) or 0
            flat.deposit = request.form.get("deposit", type=float) or 0
            db.session.commit()
            flash(f"Flat {flat.block.name}-{flat.number} updated.", "success")
        return redirect(request.referrer or url_for("admin.residents"))

    q = request.args.get("q", "").strip()
    flats = Flat.query.join(Block).filter(Flat.society_id == sid()).order_by(Block.name, Flat.number).all()
    members = Membership.query.filter_by(society_id=sid()).all()
    by_flat = {}
    for ms in members:
        by_flat.setdefault(ms.flat_id, []).append(ms)
    if q:
        ql = q.lower()
        flats = [f for f in flats if ql in f.label.lower()
                 or any(ql in ms.user.name.lower() or ql in ms.user.email.lower() for ms in by_flat.get(f.id, []))]
    staff = [ms for ms in members if ms.flat_id is None]
    return render_template("admin/residents.html", flats=flats, by_flat=by_flat, staff=staff, roles=ROLES, q=q)


@bp.route("/residents/template.csv")
def residents_template():
    data = "block,flat,area_sqft,name,email,phone,role\nA,101,1150,Asha Rao,asha@example.com,9876500001,owner\n"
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
    flats = Flat.query.join(Block).filter(Flat.society_id == sid()).order_by(Block.name, Flat.number).all()
    unpaid = Invoice.query.filter(Invoice.society_id == sid(), Invoice.status != "Paid").all()
    defaulters = {}
    for i in unpaid:
        if i.is_overdue:
            defaulters[i.flat] = defaulters.get(i.flat, 0) + i.amount
    return render_template("admin/billing.html", page=page, status=status, blocks=blocks, flats=flats,
                           defaulters=sorted(defaulters.items(), key=lambda x: -x[1])[:10])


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
    flats = Flat.query.join(Block).filter(Flat.society_id == sid()).order_by(Block.name, Flat.number).all()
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
