import secrets
from datetime import date, datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from ..extensions import db
from ..models import Visitor, Flat, Block, Membership, VISITOR_TYPES
from ..helpers import current_membership, get_scoped, notify, flat_user_ids, role_required, resident_required

bp = Blueprint("gate", __name__, url_prefix="/gate")


def _today_start():
    return datetime.combine(date.today(), datetime.min.time())


@bp.route("/console", methods=["GET", "POST"])
@login_required
@role_required("guard", "admin")
def console():
    m = current_membership()
    s = m.society_id
    if request.method == "POST":
        action = request.form.get("action")
        if action == "log":
            flat_id = request.form.get("flat_id", type=int)
            flat = db.session.get(Flat, flat_id) if flat_id else None
            name = request.form.get("name", "").strip()
            if not flat or flat.society_id != s or not name:
                flash("Choose a flat and enter the visitor's name.", "error")
            else:
                v = Visitor(society_id=s, flat_id=flat.id, name=name, phone=request.form.get("phone", "").strip(),
                            kind=request.form.get("kind", "Guest"), vehicle=request.form.get("vehicle", "").strip(),
                            status="Waiting", logged_by=current_user.id)
                db.session.add(v)
                db.session.flush()
                notify(flat_user_ids(flat.id), f"{v.kind}: {name} is at the gate. Approve entry?",
                       url_for("gate.my_visitors"))
                db.session.commit()
                flash(f"Approval request sent to {flat.label}.", "success")
        elif action == "passcode":
            code = request.form.get("code", "").strip()
            v = Visitor.query.filter_by(society_id=s, passcode=code, status="Expected").first()
            if v and (v.expected_on is None or v.expected_on == date.today()):
                v.status, v.entry_at, v.logged_by = "Inside", datetime.now(), current_user.id
                notify(flat_user_ids(v.flat_id), f"Your guest {v.name} has entered.", url_for("gate.my_visitors"))
                db.session.commit()
                flash(f"Code valid. {v.name} for {v.flat.label} checked in.", "success")
            else:
                flash("Code not valid for today.", "error")
        return redirect(url_for("gate.console"))

    flats = (Flat.query.join(Block).filter(Flat.society_id == s).order_by(Block.name, Flat.number).all())
    waiting = Visitor.query.filter_by(society_id=s, status="Waiting").order_by(Visitor.created_at).all()
    approved = Visitor.query.filter_by(society_id=s, status="Approved").order_by(Visitor.created_at).all()
    inside = Visitor.query.filter_by(society_id=s, status="Inside").order_by(Visitor.entry_at.desc()).all()
    log = (Visitor.query.filter(Visitor.society_id == s, Visitor.created_at >= _today_start())
           .order_by(Visitor.created_at.desc()).all())
    expected = (Visitor.query.filter(Visitor.society_id == s, Visitor.status == "Expected",
                                     db.or_(Visitor.expected_on == date.today(), Visitor.expected_on.is_(None)))
                .all())
    phones = {}
    for v in waiting:
        ms = Membership.query.filter_by(flat_id=v.flat_id).all()
        phones[v.id] = [(x.user.name, x.user.phone) for x in ms if x.user.phone]
    return render_template("gate/console.html", flats=flats, waiting=waiting, approved=approved, inside=inside,
                           log=log, expected=expected, types=VISITOR_TYPES, phones=phones)


@bp.route("/visitor/<int:vid>/<action>", methods=["POST"])
@login_required
def visitor_action(vid, action):
    m = current_membership()
    v = get_scoped(Visitor, vid)
    is_gate = m.role in ("guard", "admin")
    is_flat = m.flat_id == v.flat_id
    if action in ("approve", "deny") and (is_flat or (is_gate and request.form.get("override"))):
        if v.status == "Waiting":
            v.status = "Approved" if action == "approve" else "Denied"
            v.decided_by = current_user.id
            flash(f"{v.name}: {v.status.lower()}.", "success")
    elif action == "enter" and is_gate and v.status == "Approved":
        v.status, v.entry_at = "Inside", datetime.now()
    elif action == "exit" and is_gate and v.status == "Inside":
        v.status, v.exit_at = "Exited", datetime.now()
    elif action == "cancel" and is_flat and v.status == "Expected":
        db.session.delete(v)
        flash("Pre-approval cancelled.", "success")
    else:
        abort(403)
    db.session.commit()
    return redirect(request.referrer or url_for("main.home"))


@bp.route("/my-visitors", methods=["GET", "POST"])
@login_required
@resident_required
def my_visitors():
    m = current_membership()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Enter your guest's name.", "error")
            return redirect(url_for("gate.my_visitors"))
        try:
            day = date.fromisoformat(request.form.get("day") or date.today().isoformat())
        except ValueError:
            day = date.today()
        code = f"{secrets.randbelow(10 ** 6):06d}"
        db.session.add(Visitor(society_id=m.society_id, flat_id=m.flat_id, name=name,
                               phone=request.form.get("phone", "").strip(), kind=request.form.get("kind", "Guest"),
                               status="Expected", passcode=code, expected_on=day, logged_by=current_user.id))
        db.session.commit()
        flash(f"Guest pre-approved. Share entry code {code} with {name}.", "success")
        return redirect(url_for("gate.my_visitors"))
    waiting = Visitor.query.filter_by(flat_id=m.flat_id, status="Waiting").all()
    expected = (Visitor.query.filter(Visitor.flat_id == m.flat_id, Visitor.status == "Expected",
                                     Visitor.expected_on >= date.today()).order_by(Visitor.expected_on).all())
    history = (Visitor.query.filter(Visitor.flat_id == m.flat_id, Visitor.status != "Expected")
               .order_by(Visitor.created_at.desc()).limit(50).all())
    return render_template("gate/my_visitors.html", waiting=waiting, expected=expected, history=history,
                           types=VISITOR_TYPES, today=date.today())
