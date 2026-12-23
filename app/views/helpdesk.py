from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from ..extensions import db
from ..models import Ticket, TicketComment, TICKET_CATEGORIES, TICKET_STATUSES
from ..helpers import current_membership, get_scoped, notify, admin_user_ids, flat_user_ids

bp = Blueprint("helpdesk", __name__, url_prefix="/helpdesk")


def _visible(t, m):
    return m.is_admin or (m.flat_id and t.flat_id == m.flat_id)


@bp.route("/")
@login_required
def tickets():
    m = current_membership()
    if m.role == "guard":
        abort(403)
    q = Ticket.query.filter(Ticket.society_id == m.society_id)
    if not m.is_admin:
        q = q.filter(Ticket.flat_id == m.flat_id)
    status = request.args.get("status", "All")
    category = request.args.get("category", "All")
    search = request.args.get("q", "").strip()
    if status == "Active":
        q = q.filter(Ticket.status.in_(["Open", "In Progress", "Hold", "Re Opened"]))
    elif status != "All":
        q = q.filter(Ticket.status == status)
    if category != "All":
        q = q.filter(Ticket.category == category)
    if search:
        q = q.filter(Ticket.title.ilike(f"%{search}%"))
    page = q.order_by(Ticket.updated_at.desc()).paginate(page=request.args.get("page", 1, type=int),
                                                          per_page=12, error_out=False)
    return render_template("helpdesk/tickets.html", page=page, status=status, category=category, q=search,
                           statuses=TICKET_STATUSES, categories=TICKET_CATEGORIES)


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new_ticket():
    m = current_membership()
    if not m.flat_id:
        flash("Only residents with a flat can raise tickets.", "error")
        return redirect(url_for("helpdesk.tickets"))
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        cat = request.form.get("category")
        if not title or cat not in TICKET_CATEGORIES:
            flash("Please choose a category and describe the issue.", "error")
            return render_template("helpdesk/ticket_form.html", categories=TICKET_CATEGORIES)
        t = Ticket(society_id=m.society_id, flat_id=m.flat_id, raised_by=current_user.id, category=cat,
                   title=title, description=request.form.get("description", ""),
                   is_common_area=request.form.get("area") == "common",
                   priority="Urgent" if request.form.get("urgent") else "Normal")
        db.session.add(t)
        db.session.flush()
        notify(admin_user_ids(), f"New {cat.lower()} ticket from {m.flat.label}: {title[:50]}",
               url_for("helpdesk.view_ticket", ticket_id=t.id))
        db.session.commit()
        flash(f"Ticket #{t.id} raised. The committee has been notified.", "success")
        return redirect(url_for("helpdesk.view_ticket", ticket_id=t.id))
    return render_template("helpdesk/ticket_form.html", categories=TICKET_CATEGORIES)


@bp.route("/<int:ticket_id>", methods=["GET", "POST"])
@login_required
def view_ticket(ticket_id):
    m = current_membership()
    t = get_scoped(Ticket, ticket_id)
    if not _visible(t, m):
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        link = url_for("helpdesk.view_ticket", ticket_id=t.id)
        if action == "comment":
            body = request.form.get("body", "").strip()
            if body:
                db.session.add(TicketComment(ticket_id=t.id, user_id=current_user.id, body=body))
                targets = admin_user_ids() if not m.is_admin else flat_user_ids(t.flat_id)
                notify([u for u in targets if u != current_user.id], f"New reply on ticket #{t.id}", link)
        elif action == "update" and m.is_admin:
            new_status = request.form.get("status")
            if new_status in TICKET_STATUSES and new_status != t.status:
                db.session.add(TicketComment(ticket_id=t.id, user_id=current_user.id,
                                             body=f"Status changed from {t.status} to {new_status}."))
                t.status = new_status
                notify(flat_user_ids(t.flat_id), f"Ticket #{t.id} is now {new_status}", link)
            t.assigned_to = request.form.get("assigned_to", "").strip() or None
            t.priority = request.form.get("priority", t.priority)
        elif action == "reopen" and t.status in ("Resolved", "Closed"):
            t.status = "Re Opened"
            db.session.add(TicketComment(ticket_id=t.id, user_id=current_user.id,
                                         body="Ticket re-opened: " + request.form.get("reason", "").strip()))
            notify(admin_user_ids(), f"Ticket #{t.id} was re-opened", link)
        elif action == "rate" and t.status in ("Resolved", "Closed") and t.raised_by == current_user.id:
            r = request.form.get("rating", type=int)
            if r and 1 <= r <= 5:
                t.rating = r
                t.feedback = request.form.get("feedback", "").strip()[:300]
                if t.status == "Resolved":
                    t.status = "Closed"
        db.session.commit()
        return redirect(url_for("helpdesk.view_ticket", ticket_id=t.id))
    return render_template("helpdesk/ticket_view.html", t=t, statuses=TICKET_STATUSES)
