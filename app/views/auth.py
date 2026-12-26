from flask import Blueprint, render_template, request, redirect, url_for, flash, session, current_app
from flask_login import login_user, logout_user, login_required, current_user
from ..extensions import db
from ..models import User, Membership, normalize_phone


def find_user(login_id):
    """Find an account by email or by mobile number."""
    login_id = (login_id or "").strip()
    if not login_id:
        return None
    if "@" in login_id:
        return User.query.filter(db.func.lower(User.email) == login_id.lower()).first()
    digits = normalize_phone(login_id)
    if len(digits) < 6:
        return None
    matches = [u for u in User.query.filter(User.phone.isnot(None)).all() if normalize_phone(u.phone) == digits]
    return matches[0] if len(matches) == 1 else None

bp = Blueprint("auth", __name__)


@bp.before_app_request
def require_new_password():
    if (current_user.is_authenticated and current_user.must_change_password
            and request.endpoint not in ("auth.profile", "auth.logout", "static")):
        flash("Welcome! Please set your own password to continue.", "info")
        return redirect(url_for("auth.profile"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.home"))
    if request.method == "POST":
        login_id = request.form.get("email", "").strip()
        user = find_user(login_id)
        if user and user.check_password(request.form.get("password", "")):
            if not user.memberships:
                flash("Your account is not linked to any society yet. Contact your society admin.", "error")
                return redirect(url_for("auth.login"))
            login_user(user, remember=bool(request.form.get("remember")))
            session["mid"] = user.memberships[0].id
            return redirect(request.args.get("next") or url_for("main.home"))
        flash("Email/mobile number or password is incorrect.", "error")
    return render_template("auth/login.html")


@bp.route("/logout")
def logout():
    # Clear our own session data first, then let Flask-Login log out. (Clearing the session
    # after logout_user() wiped its "forget me" flag, so the "Keep me signed in" cookie survived.)
    session.clear()
    logout_user()
    resp = redirect(url_for("auth.login"))
    resp.delete_cookie(current_app.config.get("REMEMBER_COOKIE_NAME", "remember_token"))
    return resp


@bp.route("/switch/<int:mid>")
@login_required
def switch(mid):
    m = db.session.get(Membership, mid)
    if m and m.user_id == current_user.id:
        session["mid"] = m.id
        flash(f"Switched to {m.label}.", "success")
    return redirect(url_for("main.home"))


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        current_user.name = request.form.get("name", current_user.name).strip() or current_user.name
        current_user.phone = request.form.get("phone", "").strip()
        new = request.form.get("new_password", "")
        if new:
            if not current_user.check_password(request.form.get("current_password", "")):
                flash("Current password is incorrect.", "error")
                return redirect(url_for("auth.profile"))
            if len(new) < 8:
                flash("New password must be at least 8 characters.", "error")
                return redirect(url_for("auth.profile"))
            current_user.set_password(new)
            current_user.must_change_password = False
        elif current_user.must_change_password:
            flash("Please set a new password (at least 8 characters).", "error")
            return redirect(url_for("auth.profile"))
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html")
