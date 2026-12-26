import os
from datetime import datetime
from flask import Flask, url_for
from flask_login import current_user
from .extensions import db, login_manager
from .models import User, Notification, Post, Meeting, Payment, Booking, Visitor
from .helpers import current_membership, money

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def nav_for(m):
    """Sidebar/command-palette modules for the current role."""
    if m is None:
        return []
    groups = [("Home", [("Dashboard", "main.home", "grid")])]
    if m.role == "guard":
        groups.append(("Gate", [("Gate console", "gate.console", "shield")]))
        return groups
    # Accounts sits right under Dashboard for everyone who has a flat
    if m.flat_id:
        groups.append(("Accounts", [("Society dues", "payments.dues", "rupee"),
                                    ("Receipts", "payments.receipts", "receipt"),
                                    ("Account statement", "payments.statement", "book")]))
    gate = ([("My visitors", "gate.my_visitors", "door")] if m.flat_id else []) + \
        ([("Gate console", "gate.console", "shield")] if m.is_admin else [])
    if gate:
        groups.append(("Gate", gate))
    groups.append(("Communications", [
        ("Notices & Discussions", "comms.posts", "chat"),
        ("Documents", "comms.documents", "folder"),
        ("Opinion Polls", "comms.polls", "poll"),
        ("Events & Meetings", "comms.meetings", "calendar"),
        ("Elections & Surveys", "comms.elections", "ballot"),
    ]))
    groups.append(("Helpdesk", [("Complaints", "helpdesk.tickets", "wrench")]))
    groups.append(("Amenities", [("Book an amenity", "amenities.index", "pool"),
                                 ("My bookings", "amenities.my_bookings", "list")]))
    if m.is_admin:
        groups.append(("Administration", [
            ("Residents & flats", "admin.residents", "users"),
            ("Billing", "admin.billing", "invoice"),
            ("Overdue dues", "admin.defaulters", "alert"),
            ("Payment verification", "admin.payments", "check"),
            ("Amenity setup", "admin.amenities", "settings"),
            ("Approvals", "admin.approvals", "inbox"),
            ("Society settings", "admin.settings", "cog"),
        ]))
    return groups


def _add_missing_columns():
    """Tiny migration step: add columns that exist in the models but not yet in the database,
    so new versions can be deployed over an existing database without losing data."""
    from sqlalchemy import inspect, text
    insp = inspect(db.engine)
    for table in db.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            sql = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(db.engine.dialect)}'
            if col.default is not None and getattr(col.default, "is_scalar", False):
                v = col.default.arg
                sql += " DEFAULT " + (("TRUE" if v else "FALSE") if isinstance(v, bool) else repr(v))
            db.session.execute(text(sql))
    db.session.commit()


def create_app(test_config=None):
    app = Flask(__name__, instance_path=os.path.join(BASE_DIR, "instance"))
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "change-me-in-production"),
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "instance", "community_gate.db")),
        UPLOAD_FOLDER=os.environ.get("UPLOAD_FOLDER", os.path.join(BASE_DIR, "uploads")),
        MAX_CONTENT_LENGTH=20 * 1024 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Behind nginx: trust its X-Forwarded-Proto/Host so links use https://your-domain
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    db.init_app(app)
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(uid):
        return db.session.get(User, int(uid))

    from .views import auth, main, comms, helpdesk, amenities, payments, gate, admin
    for bp in (auth.bp, main.bp, comms.bp, helpdesk.bp, amenities.bp, payments.bp, gate.bp, admin.bp):
        app.register_blueprint(bp)

    app.jinja_env.filters["money"] = money
    app.jinja_env.filters["dt"] = lambda d: d.strftime("%d %b %Y, %I:%M %p") if d else "–"
    app.jinja_env.filters["d"] = lambda d: d.strftime("%d %b %Y") if d else "–"

    @app.context_processor
    def inject():
        m = current_membership()
        ctx = {"m": m, "nav": nav_for(m), "now": datetime.now()}
        if m:
            ctx["unread"] = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
            ctx["recent_notes"] = (Notification.query.filter_by(user_id=current_user.id)
                                   .order_by(Notification.created_at.desc()).limit(8).all())
            ctx["palette"] = [{"label": label, "group": g, "url": url_for(ep)}
                              for g, items in ctx["nav"] for label, ep, _ in items]
            if m.is_admin:
                s = m.society_id
                ctx["pending_approvals"] = (
                    Post.query.filter_by(society_id=s, status="Pending").count()
                    + Meeting.query.filter_by(society_id=s, status="Pending").count()
                    + Booking.query.filter_by(society_id=s, status="Pending").count())
                ctx["pending_payments"] = Payment.query.filter_by(society_id=s, status="Pending").count()
            if m.role in ("guard", "admin"):
                ctx["waiting_visitors"] = Visitor.query.filter_by(society_id=m.society_id, status="Waiting").count()
        return ctx

    with app.app_context():
        db.create_all()
        _add_missing_columns()
        from .seed import seed_if_empty
        if os.environ.get("SEED_DEMO", "1") != "0":
            seed_if_empty()

    @app.cli.command("reset-demo")
    def reset_demo():
        """Drop everything and reload demo data."""
        db.drop_all()
        db.create_all()
        seed_if_empty()
        print("Demo data reloaded.")

    @app.cli.command("create-society")
    def create_society():
        """Create an empty society and its first admin (for production setup)."""
        import click
        from .models import Society, Membership
        name = click.prompt("Society name")
        city = click.prompt("City", default="")
        admin_name = click.prompt("Admin full name")
        email = click.prompt("Admin email").strip().lower()
        pw = click.prompt("Admin password", hide_input=True, confirmation_prompt=True)
        s = Society(name=name, city=city)
        db.session.add(s)
        db.session.flush()
        u = User.query.filter_by(email=email).first()
        if not u:
            u = User(name=admin_name, email=email)
            u.set_password(pw)
            db.session.add(u)
            db.session.flush()
        db.session.add(Membership(user_id=u.id, society_id=s.id, role="admin"))
        db.session.commit()
        print(f"Created {name}. Sign in as {email}, then add flats and residents under Administration.")

    return app
