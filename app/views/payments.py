import uuid
from datetime import date
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from ..extensions import db
from ..models import Invoice, Payment, Flat
from ..helpers import current_membership, get_scoped, dues_summary, resident_required, notify, admin_user_ids

bp = Blueprint("payments", __name__, url_prefix="/accounts")

METHODS = ["UPI", "Bank Transfer", "Cheque", "Cash"]


def receipt_no(p):
    return f"RCP-{p.society_id:02d}-{p.id:05d}"


def settle(invoice, payment):
    """Mark a verified payment as settling its invoice and issue a receipt number."""
    payment.status = "Verified"
    payment.receipt_no = payment.receipt_no or receipt_no(payment)
    if invoice:
        invoice.status = "Paid"


@bp.route("/dues")
@login_required
@resident_required
def dues():
    m = current_membership()
    pending = (Invoice.query.filter(Invoice.flat_id == m.flat_id, Invoice.status != "Paid")
               .order_by(Invoice.due_on.desc()).all())
    return render_template("payments/dues.html", pending=pending, summary=dues_summary(m.flat_id),
                           methods=METHODS)


@bp.route("/checkout", methods=["POST"])
@login_required
@resident_required
def checkout():
    m = current_membership()
    ids = request.form.getlist("invoice", type=int)
    invs = [i for i in Invoice.query.filter(Invoice.id.in_(ids)).all()
            if i.flat_id == m.flat_id and i.status == "Unpaid"]
    if not invs:
        flash("Select at least one unpaid invoice.", "error")
        return redirect(url_for("payments.dues"))
    flat = db.session.get(Flat, m.flat_id)
    total = sum(i.amount for i in invs)
    return render_template("payments/checkout.html", invs=invs, total=total, advance=flat.advance_balance)


@bp.route("/pay", methods=["POST"])
@login_required
@resident_required
def pay():
    """Payment-gateway hand-off. In this build it simulates a successful online payment.
    Replace the body of this function with your gateway (Razorpay / PayU / Cashfree) order + webhook."""
    m = current_membership()
    ids = request.form.getlist("invoice", type=int)
    use_advance = bool(request.form.get("use_advance"))
    flat = db.session.get(Flat, m.flat_id)
    invs = [i for i in Invoice.query.filter(Invoice.id.in_(ids)).all()
            if i.flat_id == m.flat_id and i.status == "Unpaid"]
    if not invs:
        return redirect(url_for("payments.dues"))
    txn = "DEMO" + uuid.uuid4().hex[:10].upper()
    created = []
    for inv in invs:
        amount = inv.amount
        if use_advance and flat.advance_balance > 0:
            adv = min(flat.advance_balance, amount)
            flat.advance_balance -= adv
            p_adv = Payment(society_id=m.society_id, flat_id=m.flat_id, invoice_id=inv.id, amount=adv,
                            method="Advance", reference="Adjusted from advance", created_by=current_user.id)
            db.session.add(p_adv)
            db.session.flush()
            p_adv.status, p_adv.receipt_no = "Verified", receipt_no(p_adv)
            created.append(p_adv)
            amount -= adv
        if amount > 0.004:
            p = Payment(society_id=m.society_id, flat_id=m.flat_id, invoice_id=inv.id, amount=round(amount, 2),
                        method="Online", reference=txn, created_by=current_user.id)
            db.session.add(p)
            db.session.flush()
            p.status, p.receipt_no = "Verified", receipt_no(p)
            created.append(p)
        inv.status = "Paid"
    db.session.commit()
    flash(f"Payment successful. {len(created)} receipt(s) generated.", "success")
    return redirect(url_for("payments.receipts"))


@bp.route("/invoices/<int:invoice_id>/mark-paid", methods=["POST"])
@login_required
@resident_required
def mark_paid(invoice_id):
    """Resident reports an offline payment; the committee verifies it."""
    m = current_membership()
    inv = get_scoped(Invoice, invoice_id)
    if inv.flat_id != m.flat_id or inv.status != "Unpaid":
        abort(403)
    method = request.form.get("method")
    if method not in METHODS:
        flash("Choose how you paid.", "error")
        return redirect(url_for("payments.dues"))
    try:
        paid_on = date.fromisoformat(request.form.get("paid_on") or date.today().isoformat())
    except ValueError:
        paid_on = date.today()
    db.session.add(Payment(society_id=m.society_id, flat_id=m.flat_id, invoice_id=inv.id, amount=inv.amount,
                           method=method, reference=request.form.get("reference", "").strip()[:80],
                           paid_on=paid_on, created_by=current_user.id))
    inv.status = "Pending Verification"
    notify(admin_user_ids(), f"{m.flat.label} reported a {method} payment of ₹{inv.amount:,.2f}",
           url_for("admin.payments"))
    db.session.commit()
    flash("Thanks. The committee will verify your payment and issue a receipt.", "success")
    return redirect(url_for("payments.dues"))


@bp.route("/receipts")
@login_required
@resident_required
def receipts():
    m = current_membership()
    items = Payment.query.filter_by(flat_id=m.flat_id).order_by(Payment.created_at.desc()).all()
    return render_template("payments/receipts.html", items=items)


@bp.route("/receipts/<int:payment_id>")
@login_required
def receipt(payment_id):
    m = current_membership()
    p = get_scoped(Payment, payment_id)
    if not (m.is_admin or p.flat_id == m.flat_id) or p.status != "Verified":
        abort(404)
    return render_template("payments/receipt.html", p=p)


@bp.route("/statement")
@login_required
@resident_required
def statement():
    m = current_membership()
    rows = []
    for i in Invoice.query.filter_by(flat_id=m.flat_id).all():
        rows.append({"date": i.issued_on, "text": i.title, "debit": i.amount, "credit": 0, "ref": f"INV-{i.id}"})
    for p in Payment.query.filter_by(flat_id=m.flat_id, status="Verified").all():
        rows.append({"date": p.paid_on, "text": f"Payment ({p.method})", "debit": 0, "credit": p.amount,
                     "ref": p.receipt_no})
    rows.sort(key=lambda r: (r["date"], r["credit"] > 0))
    bal = 0
    for r in rows:
        bal = round(bal + r["debit"] - r["credit"], 2)
        r["balance"] = bal
    return render_template("payments/statement.html", rows=rows, balance=bal, summary=dues_summary(m.flat_id))
