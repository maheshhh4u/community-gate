import os
import uuid
from datetime import datetime
from flask import (Blueprint, render_template, request, redirect, url_for, flash, abort,
                   current_app, send_from_directory)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from ..extensions import db
from ..models import (Folder, Document, Post, PostComment, Poll, PollOption, PollVote, Meeting,
                      MeetingRSVP, Election, ElectionQuestion, ElectionOption, ElectionVote, Society)
from ..helpers import current_membership, sid, get_scoped, notify, admin_user_ids, role_required

bp = Blueprint("comms", __name__, url_prefix="/communications")

ALLOWED_EXT = {"pdf", "png", "jpg", "jpeg", "doc", "docx", "xls", "xlsx", "csv", "txt", "ppt", "pptx"}
SCOPES = {"society": "Society Documents", "flat": "My Flat Documents", "personal": "Personal Documents"}


# ---------------- Documents ----------------
def _scope_filter(q, model, scope, m):
    q = q.filter(model.society_id == m.society_id, model.scope == scope)
    if scope == "flat":
        q = q.filter(model.flat_id == m.flat_id)
    elif scope == "personal":
        q = q.filter(model.owner_id == current_user.id)
    return q


def _can_write(scope, m):
    if scope == "society":
        return m.is_admin
    if scope == "flat":
        return m.flat_id is not None
    return True


@bp.route("/documents")
@login_required
def documents():
    m = current_membership()
    scope = request.args.get("tab", "society")
    if scope not in SCOPES:
        scope = "society"
    item_type = request.args.get("type", "all")
    search = request.args.get("q", "").strip()
    folder_id = request.args.get("folder", type=int)
    folder = None
    if folder_id:
        folder = get_scoped(Folder, folder_id)
        if folder.scope != scope:
            abort(404)
    folders = []
    if not folder and item_type != "documents":
        fq = _scope_filter(Folder.query, Folder, scope, m)
        if search:
            fq = fq.filter(Folder.name.ilike(f"%{search}%"))
        folders = fq.order_by(Folder.name).all()
    docs = []
    if item_type != "folders":
        dq = _scope_filter(Document.query, Document, scope, m)
        if search:  # search across all folders
            dq = dq.filter(Document.title.ilike(f"%{search}%"))
        else:
            dq = dq.filter(Document.folder_id == (folder.id if folder else None))
        docs = dq.order_by(Document.created_at.desc()).all()
    counts = {s: _scope_filter(Document.query, Document, s, m).count() for s in SCOPES}
    all_folders = _scope_filter(Folder.query, Folder, scope, m).order_by(Folder.name).all()
    return render_template("comms/documents.html", scope=scope, scopes=SCOPES, folders=folders, docs=docs,
                           folder=folder, item_type=item_type, q=search, counts=counts,
                           can_write=_can_write(scope, m), all_folders=all_folders)


@bp.route("/documents/folder", methods=["POST"])
@login_required
def new_folder():
    m = current_membership()
    scope = request.form.get("scope", "personal")
    if scope not in SCOPES or not _can_write(scope, m):
        abort(403)
    name = request.form.get("name", "").strip()
    if name:
        db.session.add(Folder(society_id=m.society_id, scope=scope, name=name,
                              flat_id=m.flat_id if scope == "flat" else None,
                              owner_id=current_user.id if scope == "personal" else None))
        db.session.commit()
        flash("Folder created.", "success")
    return redirect(url_for("comms.documents", tab=scope))


@bp.route("/documents/upload", methods=["POST"])
@login_required
def upload_document():
    m = current_membership()
    scope = request.form.get("scope", "personal")
    if scope not in SCOPES or not _can_write(scope, m):
        abort(403)
    f = request.files.get("file")
    if not f or not f.filename:
        flash("Choose a file to upload.", "error")
        return redirect(url_for("comms.documents", tab=scope))
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in ALLOWED_EXT:
        flash("That file type is not allowed.", "error")
        return redirect(url_for("comms.documents", tab=scope))
    stored = f"{uuid.uuid4().hex}.{ext}"
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], stored)
    f.save(path)
    folder_id = request.form.get("folder_id", type=int)
    if folder_id:
        folder = get_scoped(Folder, folder_id)
        if folder.scope != scope:
            folder_id = None
    db.session.add(Document(society_id=m.society_id, scope=scope, owner_id=current_user.id,
                            flat_id=m.flat_id if scope == "flat" else None, folder_id=folder_id,
                            title=request.form.get("title", "").strip() or secure_filename(f.filename),
                            filename=secure_filename(f.filename), stored_name=stored,
                            size=os.path.getsize(path)))
    db.session.commit()
    flash("Document uploaded.", "success")
    return redirect(url_for("comms.documents", tab=scope, folder=folder_id or None))


def _doc_access(doc, m):
    if doc.scope == "society":
        return True
    if doc.scope == "flat":
        return doc.flat_id == m.flat_id
    return doc.owner_id == current_user.id


@bp.route("/documents/<int:doc_id>/download")
@login_required
def download_document(doc_id):
    m = current_membership()
    doc = get_scoped(Document, doc_id)
    if not _doc_access(doc, m) or not doc.stored_name:
        abort(404)
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], doc.stored_name,
                               as_attachment=True, download_name=doc.filename)


@bp.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
def delete_document(doc_id):
    m = current_membership()
    doc = get_scoped(Document, doc_id)
    if not _doc_access(doc, m) or not (doc.owner_id == current_user.id or m.is_admin):
        abort(403)
    if doc.stored_name:
        try:
            os.remove(os.path.join(current_app.config["UPLOAD_FOLDER"], doc.stored_name))
        except OSError:
            pass
    scope = doc.scope
    db.session.delete(doc)
    db.session.commit()
    flash("Document deleted.", "success")
    return redirect(url_for("comms.documents", tab=scope))


# ---------------- Posts / Discussions ----------------
@bp.route("/posts")
@login_required
def posts():
    m = current_membership()
    q = Post.query.filter(Post.society_id == m.society_id)
    if not m.is_admin:
        q = q.filter(db.or_(Post.status == "Approved", Post.user_id == current_user.id))
    title = request.args.get("title", "").strip()
    status = request.args.get("status", "All")
    kind = request.args.get("kind", "all")
    if title:
        q = q.filter(db.or_(Post.title.ilike(f"%{title}%"), Post.body.ilike(f"%{title}%")))
    if status != "All":
        q = q.filter(Post.status == status)
    if kind == "notices":
        q = q.filter(Post.is_notice.is_(True))
    elif kind == "discussions":
        q = q.filter(Post.is_notice.is_(False))
    page = q.order_by(Post.is_notice.desc(), Post.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=15, error_out=False)
    return render_template("comms/posts.html", page=page, title=title, status=status, kind=kind)


@bp.route("/posts/new", methods=["GET", "POST"])
@login_required
def new_post():
    m = current_membership()
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        body = request.form.get("body", "").strip()
        if not title:
            flash("Please add a title.", "error")
            return render_template("comms/post_form.html")
        society = db.session.get(Society, m.society_id)
        auto = m.is_admin or not society.posts_need_approval
        p = Post(society_id=m.society_id, user_id=current_user.id, flat_id=m.flat_id, title=title,
                 body=body, is_notice=bool(request.form.get("is_notice")) and m.is_admin,
                 status="Approved" if auto else "Pending")
        db.session.add(p)
        if not auto:
            notify(admin_user_ids(), f"New post awaiting approval: {title[:60]}", url_for("admin.approvals"))
        db.session.commit()
        flash("Post published." if auto else "Post submitted. It will appear once the committee approves it.", "success")
        return redirect(url_for("comms.posts"))
    return render_template("comms/post_form.html")


@bp.route("/posts/<int:post_id>", methods=["GET", "POST"])
@login_required
def view_post(post_id):
    m = current_membership()
    p = get_scoped(Post, post_id)
    if p.status != "Approved" and not (m.is_admin or p.user_id == current_user.id):
        abort(404)
    if request.method == "POST":
        body = request.form.get("body", "").strip()
        if body and p.status == "Approved":
            db.session.add(PostComment(post_id=p.id, user_id=current_user.id, body=body))
            if p.user_id != current_user.id:
                notify([p.user_id], f"{current_user.name} commented on your post", url_for("comms.view_post", post_id=p.id))
            db.session.commit()
        return redirect(url_for("comms.view_post", post_id=p.id))
    return render_template("comms/post_view.html", p=p)


@bp.route("/posts/<int:post_id>/delete", methods=["POST"])
@login_required
def delete_post(post_id):
    m = current_membership()
    p = get_scoped(Post, post_id)
    if not (m.is_admin or p.user_id == current_user.id):
        abort(403)
    db.session.delete(p)
    db.session.commit()
    flash("Post deleted.", "success")
    return redirect(url_for("comms.posts"))


# ---------------- Opinion polls ----------------
def _can_vote_poll(poll, m):
    if poll.participants == "owners":
        return m.role in ("owner", "admin")
    return m.role in ("owner", "tenant", "admin")


@bp.route("/polls")
@login_required
def polls():
    q = request.args.get("q", "").strip()
    query = Poll.query.filter_by(society_id=sid())
    if q:
        query = query.filter(Poll.question.ilike(f"%{q}%"))
    items = query.order_by(Poll.created_at.desc()).all()
    voted = {v.poll_id for v in PollVote.query.filter_by(user_id=current_user.id).all()}
    return render_template("comms/polls.html", polls=items, q=q, voted=voted)


@bp.route("/polls/new", methods=["GET", "POST"])
@login_required
def new_poll():
    m = current_membership()
    if m.role == "guard":
        abort(403)
    if request.method == "POST":
        question = request.form.get("question", "").strip()
        options = [o.strip() for o in request.form.getlist("option") if o.strip()]
        if not question or len(options) < 2:
            flash("Add a question and at least two options.", "error")
            return render_template("comms/poll_form.html")
        exp = request.form.get("expires_at")
        poll = Poll(society_id=m.society_id, question=question, created_by=current_user.id,
                    participants=request.form.get("participants", "all"),
                    result_mode=request.form.get("result_mode", "immediate"),
                    expires_at=datetime.fromisoformat(exp) if exp else None)
        poll.options = [PollOption(text=o) for o in options]
        db.session.add(poll)
        db.session.commit()
        flash("Poll created.", "success")
        return redirect(url_for("comms.view_poll", poll_id=poll.id))
    return render_template("comms/poll_form.html")


@bp.route("/polls/<int:poll_id>", methods=["GET", "POST"])
@login_required
def view_poll(poll_id):
    m = current_membership()
    poll = get_scoped(Poll, poll_id)
    my_vote = PollVote.query.filter_by(poll_id=poll.id, user_id=current_user.id).first()
    if request.method == "POST":
        if not poll.is_open or my_vote or not _can_vote_poll(poll, m):
            flash("You can't vote on this poll.", "error")
        else:
            opt = request.form.get("option", type=int)
            if opt in {o.id for o in poll.options}:
                db.session.add(PollVote(poll_id=poll.id, option_id=opt, user_id=current_user.id))
                db.session.commit()
                flash("Thanks, your vote is recorded.", "success")
        return redirect(url_for("comms.view_poll", poll_id=poll.id))
    total = sum(len(o.votes) for o in poll.options)
    show_results = m.is_admin or poll.result_mode == "immediate" and my_vote or not poll.is_open
    return render_template("comms/poll_view.html", poll=poll, my_vote=my_vote, total=total,
                           show_results=show_results, can_vote=_can_vote_poll(poll, m),
                           show_voters=m.is_admin or poll.created_by == current_user.id or not poll.is_open)


@bp.route("/polls/<int:poll_id>/delete", methods=["POST"])
@login_required
def delete_poll(poll_id):
    m = current_membership()
    poll = get_scoped(Poll, poll_id)
    if not (m.is_admin or poll.created_by == current_user.id):
        abort(403)
    PollVote.query.filter_by(poll_id=poll.id).delete()
    db.session.delete(poll)
    db.session.commit()
    flash("Poll deleted.", "success")
    return redirect(url_for("comms.polls"))


# ---------------- Events / meetings ----------------
@bp.route("/meetings")
@login_required
def meetings():
    m = current_membership()
    tab = request.args.get("tab", "upcoming")
    q = Meeting.query.filter(Meeting.society_id == m.society_id)
    if not m.is_admin:
        q = q.filter(db.or_(Meeting.status == "Approved", Meeting.created_by == current_user.id))
    if tab == "past":
        q = q.filter(Meeting.starts_at < datetime.now()).order_by(Meeting.starts_at.desc())
    else:
        q = q.filter(Meeting.starts_at >= datetime.now()).order_by(Meeting.starts_at)
    return render_template("comms/meetings.html", items=q.all(), tab=tab)


@bp.route("/meetings/new", methods=["GET", "POST"])
@login_required
def new_meeting():
    m = current_membership()
    if m.role == "guard":
        abort(403)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        starts = request.form.get("starts_at")
        if not title or not starts:
            flash("Title and date/time are required.", "error")
            return render_template("comms/meeting_form.html")
        mt = Meeting(society_id=m.society_id, title=title, description=request.form.get("description", ""),
                     venue=request.form.get("venue", ""), starts_at=datetime.fromisoformat(starts),
                     created_by=current_user.id, status="Approved" if m.is_admin else "Pending")
        db.session.add(mt)
        if not m.is_admin:
            notify(admin_user_ids(), f"Event awaiting approval: {title[:60]}", url_for("admin.approvals"))
        db.session.commit()
        flash("Event created." if m.is_admin else "Event submitted for committee approval.", "success")
        return redirect(url_for("comms.meetings"))
    return render_template("comms/meeting_form.html")


@bp.route("/meetings/<int:meeting_id>", methods=["GET", "POST"])
@login_required
def view_meeting(meeting_id):
    m = current_membership()
    mt = get_scoped(Meeting, meeting_id)
    if mt.status != "Approved" and not (m.is_admin or mt.created_by == current_user.id):
        abort(404)
    if request.method == "POST":
        if "answer" in request.form and mt.status == "Approved":
            r = MeetingRSVP.query.filter_by(meeting_id=mt.id, user_id=current_user.id).first()
            if not r:
                r = MeetingRSVP(meeting_id=mt.id, user_id=current_user.id)
                db.session.add(r)
            r.answer = request.form["answer"] if request.form["answer"] in ("Yes", "No", "Maybe") else "Maybe"
        if "minutes" in request.form and m.is_admin:
            mt.minutes = request.form["minutes"]
        db.session.commit()
        flash("Saved.", "success")
        return redirect(url_for("comms.view_meeting", meeting_id=mt.id))
    mine = MeetingRSVP.query.filter_by(meeting_id=mt.id, user_id=current_user.id).first()
    tally = {a: sum(1 for r in mt.rsvps if r.answer == a) for a in ("Yes", "Maybe", "No")}
    return render_template("comms/meeting_view.html", mt=mt, mine=mine, tally=tally)


# ---------------- Elections & surveys ----------------
def _voter_key(e, m):
    return f"flat:{m.flat_id}" if e.kind == "election" else f"user:{current_user.id}"


def _can_vote_election(e, m):
    if e.kind == "election":
        return m.role in ("owner", "admin") and m.flat_id is not None
    return m.role in ("owner", "tenant", "admin")


@bp.route("/elections")
@login_required
def elections():
    items = Election.query.filter_by(society_id=sid()).order_by(Election.created_at.desc()).all()
    active = [e for e in items if e.is_active]
    past = [e for e in items if not e.is_active]
    return render_template("comms/elections.html", active=active, past=past)


def parse_questions(text):
    """Blocks separated by a blank line: first line is the question, the rest are options."""
    out = []
    for block in text.replace("\r", "").split("\n\n"):
        lines = [l.strip(" -•\t") for l in block.split("\n") if l.strip()]
        if len(lines) >= 3:
            out.append((lines[0], lines[1:]))
    return out


@bp.route("/elections/new", methods=["GET", "POST"])
@login_required
@role_required("admin")
def new_election():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        qs = parse_questions(request.form.get("questions", ""))
        if not title or not qs:
            flash("Add a title and at least one question with two or more options.", "error")
            return render_template("comms/election_form.html", form=request.form)
        ends = request.form.get("ends_at")
        starts = request.form.get("starts_at")
        e = Election(society_id=sid(), kind=request.form.get("kind", "survey"), title=title,
                     description=request.form.get("description", ""), created_by=current_user.id,
                     starts_at=datetime.fromisoformat(starts) if starts else datetime.now(),
                     ends_at=datetime.fromisoformat(ends) if ends else None)
        e.questions = [ElectionQuestion(text=q, options=[ElectionOption(text=o) for o in opts]) for q, opts in qs]
        db.session.add(e)
        db.session.commit()
        flash("Published.", "success")
        return redirect(url_for("comms.view_election", election_id=e.id))
    return render_template("comms/election_form.html", form={})


@bp.route("/elections/<int:election_id>", methods=["GET", "POST"])
@login_required
def view_election(election_id):
    m = current_membership()
    e = get_scoped(Election, election_id)
    key = _voter_key(e, m)
    voted = {v.question_id: v.option_id for v in ElectionVote.query.filter_by(election_id=e.id, voter_key=key)}
    if request.method == "POST":
        if not e.is_active or not _can_vote_election(e, m) or voted:
            flash("You can't vote here (already voted, closed, or not eligible).", "error")
        else:
            for q in e.questions:
                opt = request.form.get(f"q{q.id}", type=int)
                if opt not in {o.id for o in q.options}:
                    flash("Please answer every question.", "error")
                    db.session.rollback()
                    return redirect(url_for("comms.view_election", election_id=e.id))
                db.session.add(ElectionVote(election_id=e.id, question_id=q.id, option_id=opt,
                                            user_id=current_user.id, voter_key=key))
            db.session.commit()
            flash("Your response is recorded.", "success")
        return redirect(url_for("comms.view_election", election_id=e.id))
    show_results = m.is_admin or not e.is_active
    return render_template("comms/election_view.html", e=e, voted=voted, show_results=show_results,
                           can_vote=_can_vote_election(e, m))
