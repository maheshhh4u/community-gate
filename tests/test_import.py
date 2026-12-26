"""Import residents from CSV (no emails), conflicts, mobile sign-in, bulk delete."""
import io, os, re, sys, tempfile, json
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import create_app
from app.extensions import db
from app.models import Flat, Membership, User, Invoice

HERE = os.path.dirname(__file__)


def test_import():
    t = tempfile.mkdtemp()
    app = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{t}/i.db", "UPLOAD_FOLDER": t})
    c = app.test_client()
    c.post("/login", data={"email": "admin@demo.com", "password": "demo1234"})
    raw = open(os.path.join(HERE, "sample_residents.csv"), "rb").read()

    # 1) preview: 16 rows, 104 already has Abdul (demo) -> conflict
    r = c.post("/admin/residents", data={"action": "import", "csv": (io.BytesIO(raw), "r.csv")}, content_type="multipart/form-data")
    assert b"Check before importing" in r.data, r.data[:500]
    rows = json.loads(re.search(rb'name="rows" value="([^"]*)"', r.data).group(1).decode().replace("&#34;", '"').replace("&quot;", '"').replace("&#39;", "'").replace("&amp;", "&"))
    assert len(rows) == 16
    conflicts = [i for i, x in enumerate(rows) if x["conflict"]]
    assert conflicts, "expected flat 104 / 101 to conflict with demo members"

    # 2) confirm with 'overwrite' for conflicts
    data = {"action": "import_confirm", "rows": json.dumps(rows)}
    data.update({f"d_{i}": "overwrite" for i in conflicts})
    r = c.post("/admin/residents", data=data, follow_redirects=True)
    assert b"new sign-ins" in r.data and b"Abdul Kaffor A" in r.data
    with app.app_context():
        f104 = Flat.query.filter_by(number="104").first()
        names = [m.user.name for m in Membership.query.filter_by(flat_id=f104.id)]
        assert names == ["Abdul Kaffor A"], names
        assert Flat.query.filter_by(number="1").first() is not None
    # mobile with a space ("70453 70228") signs in with digits only
    pw = re.search(rb"Alfiya.*?class=\"pw\">([^<]+)<", r.data, re.S).group(1).decode()
    c2 = app.test_client()
    r2 = c2.post("/login", data={"email": "7045370228", "password": pw}, follow_redirects=True)
    assert b"set your own password" in r2.data

    # 3) re-import same file: everything conflicts -> 'skip' leaves data unchanged, 'add' adds co-members
    r = c.post("/admin/residents", data={"action": "import", "csv": (io.BytesIO(raw), "r.csv")}, content_type="multipart/form-data")
    assert b"already have people" in r.data
    rows = json.loads(re.search(rb'name="rows" value="([^"]*)"', r.data).group(1).decode().replace("&#34;", '"').replace("&quot;", '"').replace("&#39;", "'").replace("&amp;", "&"))
    data = {"action": "import_confirm", "rows": json.dumps(rows)}
    data.update({f"d_{i}": "skip" for i, x in enumerate(rows) if x["conflict"]})
    r = c.post("/admin/residents", data=data, follow_redirects=True)
    assert b"0 added" in r.data

    # 4) bulk: remove people from flats 1 and 2, then delete them; delete a demo flat that has bills
    with app.app_context():
        ids = [Flat.query.filter_by(number=n).first().id for n in ("1", "2")]
        f512 = Flat.query.filter_by(number="512").first().id
        assert Invoice.query.filter_by(flat_id=f512).count() > 0
    r = c.post("/admin/residents", data={"action": "clear_members", "flat_ids": ids}, follow_redirects=True)
    assert b"Removed 2 member" in r.data
    r = c.post("/admin/residents", data={"action": "delete_flats", "flat_ids": ids + [f512]}, follow_redirects=True)
    assert b"Deleted 3 flat" in r.data
    with app.app_context():
        assert Flat.query.filter_by(number="1").first() is None
        assert Invoice.query.filter_by(flat_id=f512).count() == 0
        own = Membership.query.join(User).filter(User.email == "admin@demo.com").first().flat_id
    # admin's own flat is protected
    r = c.post("/admin/residents", data={"action": "delete_flats", "flat_ids": [own]}, follow_redirects=True)
    assert b"skipped because it" in r.data
    # pages still render after deletions
    for u in ["/admin/residents", "/admin/billing", "/admin/payments", "/gate/console", "/helpdesk/", "/communications/posts"]:
        assert c.get(u).status_code == 200, u
    # re-adding people removed earlier gives them fresh sign-in details
    r = c.post("/admin/residents", data={"action": "add", "name": "Sohaib Sagir Shaikh", "phone": "9796339303",
                                        "role": "owner", "number": "1"}, follow_redirects=True)
    assert b"Temporary password" in r.data and b"Mobile 9796339303" in r.data
    print("IMPORT TESTS PASSED")


if __name__ == "__main__":
    test_import()
