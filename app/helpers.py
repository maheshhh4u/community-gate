"""Session/tenant helpers shared by all modules."""
from functools import wraps
from datetime import date
from flask import session, abort, redirect, url_for, flash, g
from flask_login import current_user
from .extensions import db
from .models import Membership, Notification, Invoice, Flat


def current_membership():
    if not current_user.is_authenticated:
        return None
    if "m" in g.__dict__:
        return g.m
    m = None
    mid = session.get("mid")
    if mid:
        m = db.session.get(Membership, mid)
        if m and m.user_id != current_user.id:
            m = None
    if m is None and current_user.memberships:
        m = current_user.memberships[0]
        session["mid"] = m.id
    g.m = m
    return m


def sid():
    """Current society id — every query is scoped by this."""
    m = current_membership()
    return m.society_id if m else None


def role_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            m = current_membership()
            if not m:
                return redirect(url_for("auth.login"))
            if m.role not in roles:
                flash("You don't have access to that page.", "error")
                return redirect(url_for("main.home"))
            return fn(*a, **kw)
        return wrapper
    return deco


def resident_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        m = current_membership()
        if not m or not m.flat_id:
            flash("This page is for residents with a flat.", "error")
            return redirect(url_for("main.home"))
        return fn(*a, **kw)
    return wrapper


def get_scoped(model, obj_id):
    """Fetch a row by id, 404 unless it belongs to the current society."""
    obj = db.session.get(model, obj_id)
    if not obj or getattr(obj, "society_id", None) != sid():
        abort(404)
    return obj


def notify(user_ids, text, link=None):
    for uid in set(user_ids):
        db.session.add(Notification(society_id=sid(), user_id=uid, text=text, link=link))


def flat_user_ids(flat_id):
    return [m.user_id for m in Membership.query.filter_by(flat_id=flat_id).all()]


def admin_user_ids(society_id=None):
    return [m.user_id for m in Membership.query.filter_by(society_id=society_id or sid(), role="admin").all()]


def dues_summary(flat_id):
    invs = Invoice.query.filter(Invoice.flat_id == flat_id, Invoice.status != "Paid").all()
    total = sum(i.amount for i in invs)
    overdue = sum(i.amount for i in invs if i.due_on < date.today())
    flat = db.session.get(Flat, flat_id)
    return {"total": total, "overdue": overdue, "count": len(invs),
            "advance": flat.advance_balance if flat else 0, "deposit": flat.deposit if flat else 0}


def money(v):
    return "₹{:,.2f}".format(v or 0)


def _natural(text):
    import re
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text or "")]


def _sorted_flats(society_id):
    flats = Flat.query.filter_by(society_id=society_id).all()
    return sorted(flats, key=lambda f: (_natural(f.block.name if f.block else ""), _natural(f.number)))
