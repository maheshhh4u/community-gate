from datetime import datetime, timedelta, date
from flask import Blueprint, render_template, request, redirect, url_for
from flask_login import login_required, current_user
from ..extensions import db
from ..models import (Ticket, TICKET_CATEGORIES, TICKET_STATUSES, Post, Poll, Meeting, Booking,
                      Visitor, Notification, Invoice, Payment, Flat, Membership)
from ..helpers import current_membership, sid, dues_summary

bp = Blueprint("main", __name__)

DURATIONS = {"7": "Last 7 days", "30": "Last 30 days", "90": "Last 90 days", "365": "Last 12 months"}


def ticket_chart(query):
    """Rows of {category, total, segments:[(status, count)]} for a stacked bar chart."""
    rows, max_total = [], 0
    for cat in TICKET_CATEGORIES:
        segs = []
        for st in TICKET_STATUSES:
            c = query.filter(Ticket.category == cat, Ticket.status == st).count()
            if c:
                segs.append((st, c))
        total = sum(c for _, c in segs)
        if total:
            rows.append({"category": cat, "total": total, "segments": segs})
            max_total = max(max_total, total)
    return rows, max_total


@bp.route("/")
@login_required
def home():
    m = current_membership()
    if m.role == "guard":
        return redirect(url_for("gate.console"))
    days = request.args.get("days", "30")
    if days not in DURATIONS:
        days = "30"
    since = datetime.now() - timedelta(days=int(days))

    tq = Ticket.query.filter(Ticket.society_id == m.society_id, Ticket.created_at >= since)
    if not m.is_admin:
        tq = tq.filter(Ticket.flat_id == m.flat_id)
    chart, chart_max = ticket_chart(tq)

    dues = dues_summary(m.flat_id) if m.flat_id else None
    notices = (Post.query.filter_by(society_id=m.society_id, status="Approved")
               .order_by(Post.is_notice.desc(), Post.created_at.desc()).limit(4).all())
    open_polls = [p for p in Poll.query.filter_by(society_id=m.society_id)
                  .order_by(Poll.created_at.desc()).limit(10).all() if p.is_open][:3]
    meetings = (Meeting.query.filter(Meeting.society_id == m.society_id, Meeting.status == "Approved",
                                     Meeting.starts_at >= datetime.now())
                .order_by(Meeting.starts_at).limit(3).all())
    bookings = []
    visitors_today = []
    if m.flat_id:
        bookings = (Booking.query.filter(Booking.flat_id == m.flat_id, Booking.day >= date.today(),
                                         Booking.status.in_(["Confirmed", "Pending"]))
                    .order_by(Booking.day, Booking.start_hour).limit(3).all())
        start = datetime.combine(date.today(), datetime.min.time())
        visitors_today = (Visitor.query.filter(Visitor.flat_id == m.flat_id, Visitor.created_at >= start)
                          .order_by(Visitor.created_at.desc()).all())
    waiting_mine = Visitor.query.filter_by(flat_id=m.flat_id, status="Waiting").all() if m.flat_id else []

    admin_stats = None
    if m.is_admin:
        s = m.society_id
        unpaid = Invoice.query.filter(Invoice.society_id == s, Invoice.status != "Paid").all()
        month_start = date.today().replace(day=1)
        admin_stats = {
            "flats": Flat.query.filter_by(society_id=s).count(),
            "residents": Membership.query.filter(Membership.society_id == s,
                                                 Membership.role.in_(["owner", "tenant", "admin"])).count(),
            "outstanding": sum(i.amount for i in unpaid),
            "defaulters": len({i.flat_id for i in unpaid if i.is_overdue}),
            "collected": sum(p.amount for p in Payment.query.filter(
                Payment.society_id == s, Payment.status == "Verified", Payment.paid_on >= month_start)),
            "open_tickets": Ticket.query.filter(Ticket.society_id == s,
                                                Ticket.status.in_(["Open", "In Progress", "Re Opened", "Hold"])).count(),
            "visitors_today": Visitor.query.filter(
                Visitor.society_id == s,
                Visitor.created_at >= datetime.combine(date.today(), datetime.min.time())).count(),
        }

    return render_template("dashboard.html", days=days, durations=DURATIONS, chart=chart,
                           chart_max=chart_max, statuses=TICKET_STATUSES, dues=dues, notices=notices,
                           open_polls=open_polls, meetings=meetings, bookings=bookings,
                           visitors_today=visitors_today, waiting_mine=waiting_mine,
                           admin_stats=admin_stats, refreshed=datetime.now())


@bp.route("/notifications/<int:nid>")
@login_required
def open_notification(nid):
    n = db.session.get(Notification, nid)
    if not n or n.user_id != current_user.id:
        return redirect(url_for("main.home"))
    n.is_read = True
    db.session.commit()
    return redirect(n.link or url_for("main.home"))


@bp.route("/notifications/read-all", methods=["POST"])
@login_required
def read_all():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return redirect(request.referrer or url_for("main.home"))
