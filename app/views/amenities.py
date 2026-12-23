from datetime import date, datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from ..extensions import db
from ..models import Amenity, Booking, Society
from ..helpers import current_membership, get_scoped, dues_summary, notify, admin_user_ids

bp = Blueprint("amenities", __name__, url_prefix="/amenities")


def blocked_for_dues(m):
    society = db.session.get(Society, m.society_id)
    if not society.block_amenities_for_defaulters or not m.flat_id:
        return False
    return dues_summary(m.flat_id)["overdue"] > 0


def slots_for(amenity, day):
    taken = {}
    for b in Booking.query.filter(Booking.amenity_id == amenity.id, Booking.day == day,
                                  Booking.status.in_(["Confirmed", "Pending"])):
        k = (b.start_hour, b.start_min)
        taken[k] = taken.get(k, 0) + 1
    out = []
    t = amenity.open_hour * 60
    while t + amenity.slot_minutes <= amenity.close_hour * 60:
        h, mi = divmod(t, 60)
        e = t + amenity.slot_minutes
        past = day == date.today() and datetime.now().hour * 60 + datetime.now().minute >= t
        left = amenity.capacity - taken.get((h, mi), 0)
        out.append({"h": h, "m": mi, "label": f"{h:02d}:{mi:02d} – {e // 60:02d}:{e % 60:02d}",
                    "left": left, "available": left > 0 and not past, "past": past})
        t = e
    return out


@bp.route("/")
@login_required
def index():
    m = current_membership()
    if m.role == "guard":
        abort(403)
    items = Amenity.query.filter_by(society_id=m.society_id, is_active=True).order_by(Amenity.name).all()
    return render_template("amenities/index.html", items=items, blocked=blocked_for_dues(m))


@bp.route("/<int:amenity_id>", methods=["GET", "POST"])
@login_required
def book(amenity_id):
    m = current_membership()
    a = get_scoped(Amenity, amenity_id)
    if not m.flat_id:
        flash("Only residents with a flat can book amenities.", "error")
        return redirect(url_for("amenities.index"))
    if blocked_for_dues(m):
        return redirect(url_for("amenities.index"))
    try:
        day = date.fromisoformat(request.values.get("day", date.today().isoformat()))
    except ValueError:
        day = date.today()
    if day < date.today() or day > date.today() + timedelta(days=30):
        flash("You can book from today up to 30 days ahead.", "error")
        day = date.today()
    slots = slots_for(a, day)
    if request.method == "POST":
        h = request.form.get("h", type=int)
        mi = request.form.get("m", type=int, default=0)
        slot = next((s for s in slots if s["h"] == h and s["m"] == mi), None)
        if not slot or not slot["available"]:
            flash("That slot is no longer available.", "error")
            return redirect(url_for("amenities.book", amenity_id=a.id, day=day.isoformat()))
        dup = Booking.query.filter(Booking.amenity_id == a.id, Booking.flat_id == m.flat_id, Booking.day == day,
                                   Booking.start_hour == h, Booking.start_min == mi,
                                   Booking.status.in_(["Confirmed", "Pending"])).first()
        if dup:
            flash("Your flat already has this slot.", "error")
            return redirect(url_for("amenities.book", amenity_id=a.id, day=day.isoformat()))
        b = Booking(society_id=m.society_id, amenity_id=a.id, flat_id=m.flat_id, user_id=current_user.id,
                    day=day, start_hour=h, start_min=mi, guests=max(1, request.form.get("guests", 1, type=int)),
                    note=request.form.get("note", "")[:200],
                    status="Pending" if a.requires_approval else "Confirmed")
        db.session.add(b)
        if a.requires_approval:
            notify(admin_user_ids(), f"{a.name} booking request from {m.flat.label}", url_for("admin.approvals"))
        db.session.commit()
        flash("Booking requested. You'll be notified once approved." if a.requires_approval
              else f"{a.name} booked for {day:%d %b}, {slot['label']}.", "success")
        return redirect(url_for("amenities.my_bookings"))
    days = [date.today() + timedelta(days=i) for i in range(14)]
    return render_template("amenities/book.html", a=a, day=day, slots=slots, days=days)


@bp.route("/my-bookings")
@login_required
def my_bookings():
    m = current_membership()
    items = []
    if m.flat_id:
        items = Booking.query.filter_by(flat_id=m.flat_id).order_by(Booking.day.desc(), Booking.start_hour.desc()).all()
    return render_template("amenities/my_bookings.html", items=items, today=date.today(),
                           blocked=blocked_for_dues(m))


@bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@login_required
def cancel(booking_id):
    m = current_membership()
    b = get_scoped(Booking, booking_id)
    if not (m.is_admin or b.flat_id == m.flat_id):
        abort(403)
    if b.status in ("Confirmed", "Pending") and b.day >= date.today():
        b.status = "Cancelled"
        db.session.commit()
        flash("Booking cancelled.", "success")
    return redirect(request.referrer or url_for("amenities.my_bookings"))
