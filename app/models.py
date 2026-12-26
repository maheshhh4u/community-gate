"""Data model. Every society-owned table carries society_id (multi-tenant from day one)."""
from datetime import datetime, date
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from .extensions import db


def now():
    return datetime.now()


class Society(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    city = db.Column(db.String(80))
    # Society rules
    block_amenities_for_defaulters = db.Column(db.Boolean, default=True)
    posts_need_approval = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=now)


class Block(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    name = db.Column(db.String(40), nullable=False)


class Flat(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    block_id = db.Column(db.Integer, db.ForeignKey("block.id"), nullable=False)
    number = db.Column(db.String(20), nullable=False)
    area_sqft = db.Column(db.Integer, default=0)
    advance_balance = db.Column(db.Float, default=0)
    deposit = db.Column(db.Float, default=0)
    block = db.relationship("Block")

    @property
    def label(self):
        # Single-building societies leave the block empty, so the flat shows as just "104"
        return f"{self.block.name}-{self.number}" if self.block and self.block.name else self.number


NOMAIL_DOMAIN = "nomail.local"  # placeholder email for people who sign in with their mobile number


def normalize_phone(raw):
    """Keep digits only; drop a leading 91 country code from 12-digit Indian numbers."""
    d = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    return d


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False)
    phone = db.Column(db.String(20))
    password_hash = db.Column(db.String(255))
    must_change_password = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=now)

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return bool(self.password_hash) and check_password_hash(self.password_hash, pw)

    @property
    def has_email(self):
        return bool(self.email) and not self.email.endswith("@" + NOMAIL_DOMAIN)

    @property
    def display_email(self):
        return self.email if self.has_email else ""

    @property
    def initials(self):
        parts = self.name.split()
        return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


class Membership(db.Model):
    """A user's role in one society (and optionally one flat). A user can have several."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    flat_id = db.Column(db.Integer, db.ForeignKey("flat.id"))
    role = db.Column(db.String(20), nullable=False)  # admin | owner | tenant | guard
    since = db.Column(db.Date, default=date.today)
    user = db.relationship("User", backref="memberships")
    society = db.relationship("Society")
    flat = db.relationship("Flat")

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_resident(self):
        return self.role in ("owner", "tenant", "admin") and self.flat_id is not None

    @property
    def label(self):
        flat = f" ({self.flat.label})" if self.flat else ""
        return f"{self.society.name}{flat}"


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    text = db.Column(db.String(300))
    link = db.Column(db.String(200))
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=now)


# ---------------- Helpdesk ----------------
TICKET_CATEGORIES = ["Electrical", "Plumbing", "Common area", "Housekeeping", "Security", "Lift", "Carpentry", "Other"]
TICKET_STATUSES = ["Open", "In Progress", "Hold", "Resolved", "Closed", "Re Opened"]


class Ticket(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    flat_id = db.Column(db.Integer, db.ForeignKey("flat.id"))
    raised_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    category = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    is_common_area = db.Column(db.Boolean, default=False)
    priority = db.Column(db.String(10), default="Normal")
    status = db.Column(db.String(20), default="Open")
    assigned_to = db.Column(db.String(120))
    rating = db.Column(db.Integer)
    feedback = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=now)
    updated_at = db.Column(db.DateTime, default=now, onupdate=now)
    flat = db.relationship("Flat")
    user = db.relationship("User")
    comments = db.relationship("TicketComment", order_by="TicketComment.created_at", cascade="all,delete")


class TicketComment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("ticket.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    body = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=now)
    user = db.relationship("User")


# ---------------- Communications ----------------
class Folder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    scope = db.Column(db.String(10), nullable=False)  # society | flat | personal
    flat_id = db.Column(db.Integer)
    owner_id = db.Column(db.Integer)
    name = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=now)


class Document(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    scope = db.Column(db.String(10), nullable=False)
    flat_id = db.Column(db.Integer)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    folder_id = db.Column(db.Integer, db.ForeignKey("folder.id"))
    title = db.Column(db.String(200), nullable=False)
    filename = db.Column(db.String(255))
    stored_name = db.Column(db.String(255))
    size = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=now)
    owner = db.relationship("User")
    folder = db.relationship("Folder")


class Post(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    flat_id = db.Column(db.Integer, db.ForeignKey("flat.id"))
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text)
    is_notice = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(12), default="Pending")  # Pending | Approved | Rejected
    created_at = db.Column(db.DateTime, default=now)
    user = db.relationship("User")
    flat = db.relationship("Flat")
    comments = db.relationship("PostComment", order_by="PostComment.created_at", cascade="all,delete")


class PostComment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey("post.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    body = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=now)
    user = db.relationship("User")


class Poll(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    question = db.Column(db.String(300), nullable=False)
    participants = db.Column(db.String(20), default="all")  # all | owners
    result_mode = db.Column(db.String(20), default="immediate")  # immediate | after_expiry
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now)
    expires_at = db.Column(db.DateTime)
    creator = db.relationship("User")
    options = db.relationship("PollOption", cascade="all,delete", order_by="PollOption.id")

    @property
    def is_open(self):
        return self.expires_at is None or self.expires_at > now()


class PollOption(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    poll_id = db.Column(db.Integer, db.ForeignKey("poll.id"), nullable=False)
    text = db.Column(db.String(200), nullable=False)
    votes = db.relationship("PollVote", cascade="all,delete")


class PollVote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    poll_id = db.Column(db.Integer, db.ForeignKey("poll.id"), nullable=False)
    option_id = db.Column(db.Integer, db.ForeignKey("poll_option.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=now)
    user = db.relationship("User")
    __table_args__ = (db.UniqueConstraint("poll_id", "user_id"),)


class Meeting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    venue = db.Column(db.String(160))
    starts_at = db.Column(db.DateTime, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    status = db.Column(db.String(12), default="Pending")
    minutes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=now)
    creator = db.relationship("User")
    rsvps = db.relationship("MeetingRSVP", cascade="all,delete")


class MeetingRSVP(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    meeting_id = db.Column(db.Integer, db.ForeignKey("meeting.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    answer = db.Column(db.String(10))  # Yes | No | Maybe
    __table_args__ = (db.UniqueConstraint("meeting_id", "user_id"),)


class Election(db.Model):
    """Elections (one vote per flat, owners only) and surveys (one response per resident)."""
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    kind = db.Column(db.String(10), default="survey")  # election | survey
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    starts_at = db.Column(db.DateTime, default=now)
    ends_at = db.Column(db.DateTime)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now)
    questions = db.relationship("ElectionQuestion", cascade="all,delete", order_by="ElectionQuestion.id")

    @property
    def is_active(self):
        n = now()
        return self.starts_at <= n and (self.ends_at is None or self.ends_at > n)


class ElectionQuestion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    election_id = db.Column(db.Integer, db.ForeignKey("election.id"), nullable=False)
    text = db.Column(db.String(300), nullable=False)
    options = db.relationship("ElectionOption", cascade="all,delete", order_by="ElectionOption.id")


class ElectionOption(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey("election_question.id"), nullable=False)
    text = db.Column(db.String(200), nullable=False)
    votes = db.relationship("ElectionVote", cascade="all,delete")


class ElectionVote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    election_id = db.Column(db.Integer, db.ForeignKey("election.id"), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey("election_question.id"), nullable=False)
    option_id = db.Column(db.Integer, db.ForeignKey("election_option.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    voter_key = db.Column(db.String(40), nullable=False)  # "flat:12" for elections, "user:5" for surveys
    __table_args__ = (db.UniqueConstraint("question_id", "voter_key"),)


# ---------------- Amenities ----------------
class Amenity(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(300))
    icon = db.Column(db.String(30), default="star")
    capacity = db.Column(db.Integer, default=1)  # concurrent bookings per slot
    open_hour = db.Column(db.Integer, default=6)
    close_hour = db.Column(db.Integer, default=22)
    slot_minutes = db.Column(db.Integer, default=60)
    fee = db.Column(db.Float, default=0)
    requires_approval = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)


class Booking(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    amenity_id = db.Column(db.Integer, db.ForeignKey("amenity.id"), nullable=False)
    flat_id = db.Column(db.Integer, db.ForeignKey("flat.id"))
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    day = db.Column(db.Date, nullable=False)
    start_hour = db.Column(db.Integer, nullable=False)
    start_min = db.Column(db.Integer, default=0)
    guests = db.Column(db.Integer, default=1)
    note = db.Column(db.String(200))
    status = db.Column(db.String(12), default="Confirmed")  # Pending | Confirmed | Rejected | Cancelled
    created_at = db.Column(db.DateTime, default=now)
    amenity = db.relationship("Amenity")
    flat = db.relationship("Flat")
    user = db.relationship("User")

    @property
    def slot_label(self):
        s = self.start_hour * 60 + self.start_min
        e = s + self.amenity.slot_minutes
        return f"{s // 60:02d}:{s % 60:02d} – {e // 60:02d}:{e % 60:02d}"


# ---------------- Accounts ----------------
class Invoice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    flat_id = db.Column(db.Integer, db.ForeignKey("flat.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    issued_on = db.Column(db.Date, default=date.today)
    due_on = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(24), default="Unpaid")  # Unpaid | Pending Verification | Paid
    flat = db.relationship("Flat")

    @property
    def is_overdue(self):
        return self.status != "Paid" and self.due_on < date.today()


class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    flat_id = db.Column(db.Integer, db.ForeignKey("flat.id"), nullable=False)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id"))
    amount = db.Column(db.Float, nullable=False)
    method = db.Column(db.String(20))  # Online | UPI | Cash | Cheque | Bank Transfer | Advance
    reference = db.Column(db.String(80))
    status = db.Column(db.String(12), default="Pending")  # Pending | Verified | Rejected
    receipt_no = db.Column(db.String(30))
    paid_on = db.Column(db.Date, default=date.today)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now)
    invoice = db.relationship("Invoice")
    flat = db.relationship("Flat")


# ---------------- Gate ----------------
VISITOR_TYPES = ["Guest", "Delivery", "Cab", "Service / Daily help", "Other"]


class Visitor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    society_id = db.Column(db.Integer, db.ForeignKey("society.id"), nullable=False, index=True)
    flat_id = db.Column(db.Integer, db.ForeignKey("flat.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20))
    kind = db.Column(db.String(30), default="Guest")
    vehicle = db.Column(db.String(20))
    # Expected (pre-approved) -> Waiting (at gate) -> Approved/Denied -> Inside -> Exited
    status = db.Column(db.String(12), default="Waiting")
    passcode = db.Column(db.String(8), index=True)
    expected_on = db.Column(db.Date)
    logged_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    decided_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now)
    entry_at = db.Column(db.DateTime)
    exit_at = db.Column(db.DateTime)
    flat = db.relationship("Flat")
