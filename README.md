# Knock-In · Gate & Society

A society management app for apartment communities: gate/visitor management, notices and discussions,
documents, opinion polls, events and meetings, elections and surveys, helpdesk complaints, amenity booking,
maintenance billing, payments and receipts. Built multi-tenant from day one, so one installation can serve
many societies.

Stack: Python 3.10+, Flask, SQLAlchemy (SQLite by default, PostgreSQL in production), server-rendered
Jinja templates. No frontend build step.

## Run it locally (Windows PowerShell)

```powershell
cd $env:USERPROFILE\Downloads\community-gate
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run.py
```

Open http://localhost:5000. Demo data loads automatically on first start. Every demo account uses the password `demo1234`:

| Account | Role | What to try |
|---|---|---|
| resident@demo.com | Owner, flat C-302 (also owns a flat in a second society, so you can try the society switcher) | Approve the courier waiting at the gate, pay dues, raise a ticket, vote |
| admin@demo.com | Committee admin | Billing, verify payments, approvals, residents CSV import |
| tenant@demo.com | Tenant, flat B-201 | Same as resident, but tenants can't vote in elections |
| guard@demo.com | Security guard | Gate console: log visitors, check in pre-approved guests |

To reset the demo data:

```powershell
cd $env:USERPROFILE\Downloads\community-gate
flask --app run reset-demo
```

To run the tests:

```powershell
cd $env:USERPROFILE\Downloads\community-gate
python tests\test_smoke.py
```

## Features by module

| Module | Resident | Committee admin | Guard |
|---|---|---|---|
| Dashboard | Helpdesk chart by category and status (7/30/90/365 days), accounts summary, notices, events, today's visitors | Society KPIs: outstanding dues, defaulters, monthly collection, open tickets | Opens the gate console |
| Gate | Approve or deny visitors at the gate, pre-approve guests with a 6-digit code, visitor history | Gate console | Log visitors, call the resident, mark approvals given by phone, check in with a code, mark entry and exit, daily log |
| Notices & Discussions | Post (with optional approval), comment, search, filter | Official pinned notices, approve or reject posts | – |
| Documents | Society, My Flat and Personal tabs, folders, upload, download | Upload society documents | – |
| Opinion Polls | Create polls, vote, see results and voter list | Delete polls, see results anytime | – |
| Events & Meetings | Upcoming and past tabs, propose events, RSVP | Approve events, record minutes | – |
| Elections & Surveys | Vote (elections: one vote per flat, owners only; surveys: one response per resident) | Create elections and surveys, see live results | – |
| Helpdesk | Raise tickets (category, flat or common area, urgent), reply, re-open, rate 1–5 stars | Change status, assign, set priority, reply | – |
| Amenities | Pick a day and slot, booking capacity per slot, cancel; blocked automatically when dues are overdue | Add and edit amenities, hours, slot length, fees, approval rule; approve bookings | – |
| Accounts | Pending dues, select and pay, "I've paid offline", receipts (printable), account statement with running balance, advance adjustment | Bulk invoices (fixed amount or per sq ft, by block), single invoices, verify or reject payments, record cash or cheque, advances, defaulters list | – |
| Administration | – | Residents and flats, add member, CSV bulk import, society rules, Ctrl+K module search | – |

Notifications (the bell icon) are sent for visitor approvals, new invoices, ticket updates, payment
verification and approvals.

## Project layout

```
run.py                  entry point
app/__init__.py         app factory, navigation, context
app/models.py           all tables (every society table has society_id)
app/helpers.py          tenant scoping, role checks, notifications
app/seed.py             demo data
app/views/*.py          one blueprint per module
app/templates/...       pages
app/static/app.css      the whole UI theme
tests/test_smoke.py     end-to-end test for all roles
```

## Before going live

1. **Payments.** `app/views/payments.py → pay()` simulates a successful payment. Replace it with a real
   gateway order plus a webhook that marks invoices paid, for example Razorpay, Cashfree or PayU in India.
2. **Secrets and database.** Set `SECRET_KEY` to a long random value. Set `DATABASE_URL` to PostgreSQL,
   for example `postgresql+psycopg://user:pass@host/dbname` (add `psycopg[binary]` to the requirements).
3. **Push notifications and SMS.** Notifications are in-app today. Add Firebase Cloud Messaging for the
   mobile app, and an SMS or IVR fallback for gate approvals.
4. **Mobile apps.** The pages are responsive and work on phones now. A Flutter app can later call the same
   models through a JSON API layer.
5. **No demo data in production.** Set `SEED_DEMO=0`, start with an empty database, then run
   `flask --app run create-society` to create your society and its first admin. Add flats and residents
   from Administration → Residents & flats (CSV import supported).
6. **Privacy (India: DPDP Act).** Visitor phone numbers and logs are personal data. Publish a privacy
   notice, and set a retention period for visitor logs.

## Deploy on a Linux VM (Oracle Cloud / Ubuntu)

```bash
cd ~
git clone <your-repo-url> community-gate
cd ~/community-gate
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export SECRET_KEY="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
export SEED_DEMO=0
flask --app run create-society
gunicorn -w 3 -b 127.0.0.1:8000 "run:app"
```

Put nginx in front of it (proxy to 127.0.0.1:8000) with HTTPS from Let's Encrypt, and run gunicorn as a
systemd service.
