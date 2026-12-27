# Running the ERP at the plant

For whoever installs and looks after the server. It assumes someone who
can use a Linux command line, not a Django developer.

## What runs

One server, five containers, started together by `docker compose`:

| container | what it is | keeps its data in |
|---|---|---|
| `db` | PostgreSQL 16 | the `pgdata` volume |
| `web` | the application (gunicorn, 9 workers: "Load") | nothing; it is rebuilt from the code |
| `scheduler` | the timed jobs: the morning mail, recurring invoices and entries ("Morning checks") | the database (a record of each run) |
| `proxy` | Caddy: HTTPS, and the only thing listening on ports 80/443 | the `caddy_data` volume (certificates) |
| `backup` | a nightly `pg_dump` and an archive of the attachments | `./backups` next to this file |

The business state is in two places: the database, and the files
attached to records (a PO copy, an LR scan), which live in the `media`
volume. A complete backup is both, and the nightly one takes both.

## The server

- Linux (Ubuntu 24.04 LTS is what this was written against), 4 cores,
  8 GB memory (16 GB for the pilot, docs/PILOT.md), SSD. A plant of this size fits comfortably.
- Docker Engine with the compose plugin: <https://docs.docker.com/engine/install/ubuntu/>.
- A fixed address on the plant network, so the tablets on the floor can
  find it.
- A UPS. PostgreSQL survives a power cut; a disk that dies mid-write
  sometimes does not.

### The UPS shuts the server down before its battery does

A UPS with a USB lead to the server, read by NUT. Without the lead the
UPS only delays the power cut: when its battery runs flat the server
still loses power mid-write. These steps shut the server down cleanly
after five minutes on battery, whatever the battery has left.

```sh
sudo apt install nut
sudo nut-scanner -U        # the UPS should be listed; if not, check the USB lead
```

Then, replacing `<choose one>` with any password (it stays on this
machine):

| file | lines |
|---|---|
| `/etc/nut/nut.conf` | `MODE=standalone` |
| `/etc/nut/ups.conf` | `[plant]`, then `driver = usbhid-ups` and `port = auto` |
| `/etc/nut/upsd.users` | `[upsmon]`, then `password = <choose one>` and `upsmon primary` |
| `/etc/nut/upsmon.conf` | `MONITOR plant@localhost 1 upsmon <choose one> primary`, `SHUTDOWNCMD "/sbin/shutdown -h +0"`, `NOTIFYCMD /usr/sbin/upssched`, `NOTIFYFLAG ONBATT SYSLOG+EXEC`, `NOTIFYFLAG ONLINE SYSLOG+EXEC` |
| `/etc/nut/upssched.conf` | `CMDSCRIPT /etc/nut/upssched-cmd`, `PIPEFN /run/nut/upssched.pipe`, `LOCKFN /run/nut/upssched.lock`, `AT ONBATT * START-TIMER onbatt 300`, `AT ONLINE * CANCEL-TIMER onbatt` |
| `/etc/nut/upssched-cmd` | `#!/bin/sh`, then `[ "$1" = onbatt ] && /usr/sbin/upsmon -c fsd`; make it executable (`sudo chmod +x`) |

```sh
sudo systemctl restart nut-server nut-monitor
upsc plant@localhost battery.charge    # a number: NUT reads the UPS
```

In the server's firmware (BIOS) set "restore on AC power loss" to
"power on", so it starts by itself when the mains returns; the
containers start with it (`restart: unless-stopped`).

**Prove it once, before the pilot**, with nobody using it: pull the
UPS's mains plug. The server should shut down after five minutes. Plug
it back in; when the server is up, `docker compose ps` should show
`web` healthy within a few minutes. A UPS that has never been tried
this way is a hope, as an unrestored backup is. These steps were
written against NUT 2.8 on Ubuntu 24.04 and have not been tried on the
plant's own UPS: some cheap units need `driver = blazer_usb` or
`nutdrv_qx` instead, which `nut-scanner` names.

## Trying it on a laptop first

To see it working before a server is bought: install Docker Desktop
(Windows or Mac) or Docker Engine (Linux), then

```sh
git clone https://github.com/sudiptobiswas24/hello-world.git erp
cd erp
cp .env.example .env
```

and set these lines in `.env`; leave the rest as they are:

| setting | on a laptop |
|---|---|
| `POSTGRES_PASSWORD`, `POSTGRES_APP_PASSWORD`, `DJANGO_SECRET_KEY` | 64 hex characters each, all three different: `openssl rand -hex 32`, or `python -c "import secrets; print(secrets.token_hex(32))"` |
| `ERP_FIELD_KEYS` | `openssl rand -base64 32 \| tr '+/' '-_'` (keep the `=` it ends with) |
| `ERP_SITE` | `http://localhost` |
| `ERP_TLS` | empty |
| `DJANGO_ALLOWED_HOSTS` | `localhost` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `http://localhost` |
| `DJANGO_HTTPS` | `false`. Nothing leaves the laptop, so plain HTTP is safe here, and only here. |
| `ERP_PLANT_NETWORKS` | `127.0.0.1/32,172.16.0.0/12`: the laptop and Docker's own networks count as the plant |

Then start it and load the demo plant:

```sh
docker compose up -d --build
docker compose logs -f web    # wait for "Listening at: http://0.0.0.0:8000", then Ctrl-C
docker compose run --rm web python manage.py load_demo
```

Open <http://localhost>. `load_demo` makes Deccan Polysacks, a woven-sack
plant with three months of sales, purchases, production, quality,
maintenance, payroll and the CRM, and prints a login for each role, all
with one password; `--password` sets it, or one is made up and printed.
It refuses a database that already holds records, so it never reaches
real books. `docker compose down -v` stops everything and deletes the
database with it, to start again from nothing.

## First installation

```sh
sudo mkdir -p /srv && cd /srv   # the check_health cron line below expects /srv/erp
git clone https://github.com/sudiptobiswas24/hello-world.git erp
cd erp
cp .env.example .env
openssl rand -hex 32     # run three times: POSTGRES_PASSWORD, POSTGRES_APP_PASSWORD, DJANGO_SECRET_KEY
openssl rand -base64 32 | tr '+/' '-_'    # once, for ERP_FIELD_KEYS
nano .env                # fill in every line; see below
docker compose up -d --build
docker compose logs -f web   # wait for "Listening at: http://0.0.0.0:8000"
```

Compose refuses to start while any of those four is empty, and names it.

The first start builds the database from nothing and takes five to ten
minutes (ten on a 4-core test machine, 6 November 2026). Later starts take seconds; after a restore, about twenty.
Until `web` is listening the browser shows **502 Bad Gateway**: that is
Caddy saying the application is not up yet, not a fault. Wait. The build
also makes the search extension; check it as "The search extension"
below says.

The build fetches the base images from Docker Hub, which limits how
often an address may fetch without signing in. If it answers `429 Too
Many Requests`, run `docker login` with a free Docker Hub account and
build again.

Then make the first user, who can make all the others:

```sh
docker compose run --rm web python manage.py createsuperuser
```

Then the plant's books, stores and statutory figures, each seeded for the
accountant to review and none of them overwriting what is there:

```sh
docker compose run --rm web python manage.py setup_indian_books --gstin <the plant's GSTIN>
docker compose run --rm web python manage.py setup_stores
docker compose run --rm web python manage.py setup_payroll
docker compose run --rm web python manage.py setup_statutory
```

- `setup_indian_books` makes the company ready to post: rupees as its base
  currency, its year from April (only while nothing is posted), the chart of
  accounts, the GST taxes and positions, and every default account the
  application books to. `--gstin` is the plant's own registration; without
  it, enter it later under Settings > Plant's GST registration. Not under
  "GST registrations": those are the parties'.
- `setup_stores` adds the stock adjustment reasons.
- `setup_payroll` adds the payroll accounts (2410 PF, 2420 ESI, 2430 PT and
  2440 LWF payable, 6000 Wages, 6100 Employer contributions) and the
  standard pay components: Basic, DA and HRA; PF and ESI, the employee's and
  the employer's shares; professional tax; the welfare fund, both shares.
  Each statutory one is marked with its levy. An account or component
  already there is kept as it is, and so is a levy a component is already
  marked as. Run it before `setup_statutory`.
- `setup_statutory` loads the TDS, TCS, PF, ESI, bonus, overtime and minimum
  wage figures, unconfirmed: nothing posts at one until the Controller
  confirms it. Professional tax and the welfare fund load into the pay
  components marked as those levies, which `setup_payroll` made.

Take the first backup now: until one exists, `docker compose ps` shows
`web` as unhealthy and `/healthz/` says "no backup found".

```sh
docker compose run --rm backup now
```

Sign in as the first user: the sign-in asks for a code from an
authenticator app, and the password again to confirm it, and shows ten
recovery codes once. Then, in the
application: name the company (Settings > Company), make the warehouses
(Stores > Configuration > Warehouses), confirm the statutory figures and the
customs valuation defaults, and review what was seeded (Settings > Seeded
defaults).

### The search extension

A search by part of a number or a reference reads a trigram index, and
those need PostgreSQL's `pg_trgm` extension, which setup makes before the
first start builds the database. With the compose file above it is made
for you: the database's role `erp` is the server's superuser, and the
first start enables the extension as it builds the tables. Check it once
`web` is listening:

```sh
docker compose exec db psql -U erp -d erp -Atc "SELECT extname FROM pg_extension WHERE extname = 'pg_trgm'"
docker compose exec db psql -U erp -d erp -Atc "SELECT count(*) FROM pg_indexes WHERE indexname LIKE '%\_trgm'"
```

The first prints `pg_trgm` and the second `22`. On a PostgreSQL server
this compose file does not run (a managed one, or one where the role the
application migrates as is not a superuser), a superuser makes the
extension in the empty database before the first start:

```sh
psql -U postgres -d erp -c "CREATE EXTENSION IF NOT EXISTS pg_trgm"
```

Without the extension the first start does not stop: the log of `web`
says "Search indexes not created: pg_trgm could not be enabled", and every
search still works, more slowly. Before anything has been entered and
before the first backup, make the extension and build again from nothing:
`docker compose down -v` (it deletes the empty database), then
`docker compose up -d --build`. A database already in use has no
supported way yet to make the indexes afterwards (O968): do not migrate an
app back to make them, which would also undo the books' change log.

### Before people use it

Bring the old system's records in (docs/IMPORT.md: put the files in
`imports/`), then ask whether it is ready:

```sh
docker compose run --rm web python manage.py import_csv parties /app/imports/parties.csv
docker compose run --rm web python manage.py go_live_check
```

`go_live_check` lists what is missing: accounts not set, roles not made,
logins with no role or no employee, a ledger that does not balance,
stock that does not agree with it. It fails while anything would break
the first day. Run it again on the morning of go-live. docs/PILOT.md is
the fortnight before that.

### What goes in `.env`

| setting | what to put |
|---|---|
| `POSTGRES_PASSWORD` | output of `openssl rand -hex 32`. Hex only: it goes inside a URL. The database owner's: migrations, backup and restore. |
| `POSTGRES_APP_PASSWORD` | another `openssl rand -hex 32`, different from the one above. The application's own login, which owns no table, so the audit trail cannot be switched off from it. |
| `DJANGO_SECRET_KEY` | another `openssl rand -hex 32`. Signs every login. The server refuses to start without one. |
| `ERP_FIELD_KEYS` | `openssl rand -base64 32 \| tr '+/' '-_'` (or `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). Seals every login's second factor in the database, and each person's PAN, bank account number, date of birth, UAN and ESI number, so a copy of the database holds none of them. The server refuses to start without one. It is not in any backup: keep a copy off the machine, apart from the backups (see "Backups"). Lost, those particulars are lost with it. |
| `ERP_SITE` | what people type in the browser: `erp.deccanpolysacks.in`, or `erp.plant.local`, or `192.168.1.10`. |
| `ERP_TLS` | empty for a public domain name; `tls internal` for a name or address on the plant network. |
| `DJANGO_ALLOWED_HOSTS` | the same name(s) as `ERP_SITE`, comma-separated. Anything else is refused. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | the same, with `https://` in front. Without it, every form submission is refused. |
| `DJANGO_TIME_ZONE` | `Asia/Kolkata`. Shifts start at 08:00 plant time; get this wrong and every shift is read 5½ hours off. |
| `DJANGO_HTTPS` | `true`. See "Plain HTTP" below before changing it. |
| `DJANGO_TRUSTED_PROXIES` | set to `1` by docker-compose.yml for the Caddy in front. Only change it if another proxy is added in front of Caddy (then `2`): the sign-in lock reads each caller's address through them. |
| `BACKUP_AT`, `BACKUP_KEEP_DAYS` | when the nightly backup runs (plant time) and how many days of them to keep. |
| `DJANGO_ADMINS` | who is mailed when a request fails on the server (needs `EMAIL_HOST`). See "When something goes wrong". |

### HTTPS on the plant network

Passwords and the operators' PINs cross the network, so it runs over
HTTPS even inside the plant.

- **A public domain name** pointed at the server, with ports 80 and 443
  reachable from the internet: leave `ERP_TLS` empty and Caddy gets and
  renews a real certificate by itself.
- **A name or address only on the plant network**: set
  `ERP_TLS=tls internal`. Caddy makes its own certificate authority.
  Each PC and tablet must trust it once, or the browser will warn on every
  visit:

  ```sh
  docker compose cp proxy:/data/caddy/pki/authorities/local/root.crt ./plant-root.crt
  ```

  Install `plant-root.crt` as a trusted root certificate on each device
  (Windows: double-click, "Install certificate", "Local machine",
  "Trusted Root Certification Authorities". Android: Settings, Security,
  "Install a certificate", "CA certificate").

### Plain HTTP

`DJANGO_HTTPS=false` makes the application work without HTTPS. Use it
only if installing the certificate on every device is truly not
possible, and know what it means: anyone on the plant network can read
every password and PIN as it is typed. It is never the default.

### Reached from outside the plant

Staff use it on their phones away from the plant as well. The server
stays in the plant, so the floor and the weighbridge keep working when
the internet does not, and it answers the internet too:

1. A public name for it (`erp.example.in`), pointed at the plant's
   internet address, with the router forwarding ports 80 and 443 to the
   server. Leave `ERP_TLS` empty: Caddy gets a real certificate by
   itself, so no device needs `plant-root.crt`. Put the name in
   `ERP_SITE` and `DJANGO_ALLOWED_HOSTS`, and `https://` and the name in
   `DJANGO_CSRF_TRUSTED_ORIGINS`.
2. Name the plant's own address ranges in `.env`:
   `ERP_PLANT_NETWORKS=192.168.1.0/24` (several, comma-separated). The
   server does not start without it. From any other address:
   - the station pages and the admin are refused;
   - an integration's API key is refused (the scale bridges stay in the
     plant);
   - every login needs its second factor, whatever its role;
   - a login with no second factor cannot set one up: each person sets
     it up once at the plant, and the phone then signs them in from
     anywhere. A station tablet's shared login never works outside.

   Better still, give the internet its own site in `deploy/Caddyfile`,
   so a router that rewrites callers' addresses cannot make the internet
   "the plant": the server treats everything that comes through it as
   outside, whatever the address, and it refuses the plant-only pages
   itself. Keep `ERP_SITE` for the plant's own name and add:

   ```
   erp.example.in {
   	encode gzip
   	@plantonly path /admin/* /station/* /healthz/*
   	respond @plantonly "This answers only on the plant network." 403
   	reverse_proxy web:8000 {
   		header_up X-ERP-Zone public
   	}
   }
   ```
3. Inside the plant, have the plant's DNS (or the router) answer the
   public name with the server's plant address, so the tablets and scale
   bridges reach it directly and keep working without the internet.
4. Prove it from a phone on mobile data, off the plant's Wi-Fi:
   `https://erp.example.in/station/` answers "The station answers only on
   the plant network", and signing in asks for the code. On the plant's
   Wi-Fi a station tablet still opens its station. If the phone on mobile
   data is let in without the code, the server is seeing every caller as
   the router's address: fix the router's forwarding (it must not
   rewrite the caller's address) before anything else.

Sign-in guesses are already limited by name and by address
(`apps/core/auth.py`), and a session ends when idle
(`apps/core/session_limits.py`), from anywhere.

## Users and what they may do

On every start the `web` container refreshes the role groups defined
in `apps/core/management/commands/setup_roles.py`. Give each person a login
in the admin (`/admin/`, "Users") and put them in the groups that match
their job. The roles keep apart the people who prepare a document and
the people who post it; that separation is the point, so resist giving
everyone everything.

| role | for | cannot |
|---|---|---|
| Production Supervisor | work orders, issues, production, downtime, crews, maintenance jobs | change specifications, bills, routings or costing; see pay or the ledger |
| Station | the shared login on a station tablet | anything but the station |
| Production Planner | forecasts, MRP, planned orders, releasing work orders, changeover rules | record production; see pay or the ledger |
| Quality Inspector | inspections, readings, calibrations, coating checks, test certificates, incoming inspection | set the plans and limits the readings are judged against |
| Quality Manager | all of quality, complaints and corrective actions, third-party releases | |
| GST Officer | GSTR-1, GSTR-3B, ITC-04, e-invoice and e-way bill payloads | book or change an invoice or a bill |
| Bookkeeper, Controller | the ledger; the Controller posts and closes | |
| Sales Rep, AR Manager | orders and invoices; the AR Manager posts and collects | |
| Director | the managing director or the owner: every record read, the morning figures (yesterday's dispatch, production, cash, collections, overdue and late orders) and margin by customer, product and month; mailed the figures at six | add, change or post anything |
| Sales Manager | every customer; signs off the reps' discounts and the margin floor; teams, targets, price lists and campaigns | post an invoice, take a payment, or let a load past a customer's credit (the AR Manager's) |
| Purchasing Clerk, AP Manager | orders and bills; the AP Manager posts and pays, and confirms a vendor's bank account somebody else entered | approve an order or decide a requisition |
| Purchase Manager | approves purchase orders and decides requisitions; rate contracts and weight claims | pay, post a bill, or set the approval limits (the Controller's) |
| Warehouse Staff | receipts and deliveries, naming each new batch as it comes in | |
| HR Admin | employees and leave | |
| Payroll Officer | pay components (PF, ESI, PT rules), what each person is paid, working out each month's payroll | post it to the ledger or pay it: the Controller does both, and pays PF, ESI and tax over |
| Employee Self Service | leave requests and purchase requisitions | read anyone's pay, or the ledger. They do see everyone's leave requests: limiting a person to their own is not built yet |

A login alone reads nothing: every screen needs the role that shows it.

### Money controls (g98)

What one person cannot do alone with the plant's money:

- **Approve and pay.** The Purchase Manager approves orders and decides requisitions; the AP Manager pays;
  the Controller keeps the amounts above which an order waits. Give nobody both the Purchase Manager and the
  AP Manager or Controller role: `go_live_check` fails while any login may both approve an order and pay,
  and while no approval policy is in force.
- **Change where a vendor is paid.** A bank account entered or changed by one person is paid into only once
  somebody else (the AP Manager or the Controller) confirms it on the party's page. Any change to the
  number, IFSC, bank or name takes the confirmation away. Each payment keeps the account it went to as it
  read that day, and its remittance prints that.
- **Enter a vendor twice.** A GSTIN already on another party is refused, and so is a PAN, unless both
  parties hold a GSTIN (one company registered in two states).
- **Pay, or change the books, from outside the plant.** Posting or voiding a payment, confirming a bank
  account, posting a pay run or marking it paid, paying an expense claim, posting or reversing a journal
  (and running a recurring journal that posts itself), closing or reopening a month, and bringing the old
  system's records in are refused outside `ERP_PLANT_NETWORKS`, whatever the role (g98, g118). From outside,
  the books can be read, not paid from or changed.

Floor operators do not need logins of their own. A station tablet is
logged in once with a user in the Station role, and each operator then
identifies themselves at the station screen (`/station/<station code>/`)
with their employee PIN.

### Two-factor sign-in, and a lost phone

Logins that pay money, change where it goes, see pay or keep logins
(setup_roles `SECOND_FACTOR`: the Controller, AR and AP Managers,
Purchase Manager, Bookkeeper, Purchasing Clerk, Payroll Officer, HR Admin,
and every superuser) sign in with the password and then a code from an
authenticator app. Any other login may choose it from the user menu.

- First sign-in: the login sets up its phone, typing its password again,
  and is shown ten recovery codes once. Whoever holds the password first
  sets the phone up, so hand a new login's first password to its person
  only, who must change it at that first sign-in.
- A lost phone: on the Logins screen, Reset second factor, by whoever may
  set that login's password (a superuser for the Controller). Every
  session the login has ends, and it sets up a new phone at its next
  sign-in.
- The only administrator lost the phone and the recovery codes: on the
  server, `docker compose exec web python manage.py reset_second_factor
  <login>`. It is recorded in the login's history.
- Five wrong codes lock the code step for 15 minutes, and each lock after
  another, with no right code in between, lasts twice as long (a day at
  most).

API keys are what the scale bridge and other programs sign in with (see
deploy/scale_bridge/RUNBOOK.md). The scheduler prunes what each key did
to 18 months, at a quarter past three each night.

## Email

Invoices, quotations, customer statements, payment reminders, delivery
challans, purchase orders and job-work challans go by email, and each
record's page lists what went out and to whom. Until a mail server is named, sending is refused with a message
saying so, and nothing is recorded as sent. To turn it on, add to
`.env` and run `docker compose up -d`:

```
EMAIL_HOST=smtp.gmail.com        # or the company's mail provider
EMAIL_PORT=587
EMAIL_HOST_USER=accounts@deccanpolysacks.in
EMAIL_HOST_PASSWORD=<an app password, not the mailbox password>
DEFAULT_FROM_EMAIL=accounts@deccanpolysacks.in
```

## WhatsApp

Customers who opted in are told of their orders, deliveries and invoices on WhatsApp (apps/core/whatsapp.py).
Until a provider is named nothing is sent: each message is kept as failed, saying so, and the webhook refuses.
To turn it on, add to `.env` and run `docker compose up -d`:

```
WHATSAPP_PROVIDER=meta             # Meta's WhatsApp Cloud API; empty sends nothing
WHATSAPP_TOKEN=                    # the WhatsApp Business account's access token
WHATSAPP_PHONE_NUMBER_ID=          # the id of the number the messages go from
WHATSAPP_APP_SECRET=               # the app's secret, which signs every receipt Meta sends back
WHATSAPP_VERIFY_TOKEN=             # any text, typed again in Meta's webhook setup: its handshake must match it
WHATSAPP_API_BASE=                 # empty: Meta's own address
WHATSAPP_API_VERSION=              # empty: the Graph API version the code was written against
```

## GST service provider

The e-invoice (IRN) and the e-way bill go to the portal through the plant's GST service provider (apps/gst/gsp.py).
Until one is named both are uploaded by hand, as before. To turn it on, add to `.env` and run
`docker compose up -d`; the paths and codes the adapter reads are not yet confirmed with any GSP (docs/RISKS.md):

```
ERP_GSP_PROVIDER=nic_json          # the NIC JSON shapes through the GSP; empty, by hand
ERP_GSP_BASE_URL=                  # the GSP's address, https://...
ERP_GSP_USERNAME=                  # the plant's e-invoice and e-way bill API user on the portal
ERP_GSP_PASSWORD=                  # that user's password
ERP_GSP_CLIENT_ID=                 # the client id the GSP issued the plant
ERP_GSP_CLIENT_SECRET=             # the client secret the GSP issued with it
ERP_GSP_GSTIN=                     # the plant's GSTIN the documents are filed under
ERP_GSP_TIMEOUT=                   # seconds a call waits before it is "not known"; empty, 30
```

## Morning checks

Each login's home page shows what fell due for them (maintenance and
calibration due, licences to renew, bills past their MSME days,
attendance unmarked, deliveries not signed for, freight unbilled,
invoices and bills past due, drafts nobody posted, stock under its
reorder level, meters unread, complaint actions overdue). The
`scheduler` container mails the same each morning, and runs the other
jobs that come round by the clock, at the plant's time:

| at | job | what it does |
|---|---|---|
| 03:15 | `prune_api_key_uses` | keeps 18 months of what each API key did |
| 05:50 | `generate_recurring` | issues the recurring invoices and journal entries that fall due (rent accrued, insurance amortised), before the mail counts what is left; one it cannot (lines that do not balance, a date in a closed month) it names rather than forces |
| 06:00 | `morning_checks` | one mail a person with something waiting and an address; nobody else hears. Without a mail server (above) it prints the lines instead, and says so |

Each run is kept: the Health screen lists the jobs, when each last ran
and how it went, and names one that did not run on its day, failed, or
started and never finished. A job whose time passed while the server
was down runs when it is back, the same day; a day missed whole is not
made up. What a run printed:

```sh
docker compose logs --tail 100 scheduler
```

Any of them can be run by hand as well, at any time:
`docker compose run --rm web python manage.py morning_checks --dry-run`
prints without sending. A server set up before the scheduler had cron
lines for these: take them out of `crontab -e`, or the mail goes twice.

The same inbox also counts what was left incomplete and would otherwise
carry forward unseen: customers with no GST standing or GSTIN, items
with no HSN, PF or ESI members with no number, money received or paid a
week ago and applied to nothing, bank lines a week old nobody explained,
last month's depreciation or wages not posted, invoices the e-invoice
portal has not registered. Each is a link to exactly those records.

## When something goes wrong

**Every failure has a reference.** When a request fails on the server,
the person sees "Something went wrong on the server … quote its
reference, E-7K3QM". The Controller and the HR Admin find that
reference under Settings → Problems people hit, with who hit it, where,
and the traceback; once it is dealt with they say what was done, and it
leaves the open list. With `DJANGO_ADMINS` set in `.env`, the same
traceback is mailed as it happens.

**The books are checked against themselves every day.** Settings →
Health (the Controller) runs the checks that must always hold: the
trial balance balances; every posted entry balances; each receivable and
payable control account holds exactly what its open invoices and bills
say; the stock's value is the inventory accounts' balance; no shelf is
below nothing; nothing was posted into a closed month after it closed;
invoice numbers run without a gap. One that does not hold shows on the
Controller's home page and in the morning mail as "Books that do not
agree with themselves" until it is found. The same screen shows the
server: the database, whether the schema is current, the disk, and how
old the newest backup is (`BACKUP_DIR`, set by docker-compose.yml).

The same checks from the command line, for a cron line somebody is
paged on; it exits 1 when anything is wrong:

```
30 6 * * * cd /srv/erp && docker compose run --rm web python manage.py check_health
```

`docker compose ps` shows `web` as healthy or unhealthy by the same
test: `/healthz/` answers 200 when the database answers, the schema is
current, the disk has room and there is a backup from the last day, and
503 naming what does not, in words that give nothing away (it needs no
sign-in). Point whatever monitoring the plant has at it.

## When the server is down

The server is the plant's one copy of the books; a truck does not wait for it. Most outages are a power cut the
UPS rides through or a restart of a few minutes: wait, and enter what happened when it is back. For an outage
longer than the dispatch desk can hold a truck, work on paper as below, and enter it back the same day the server
returns.

**Before it happens (once, then each year).**

- The Controller sets aside a book of numbers: Settings → Downtime books → New, 50 numbers, saying where the
  paper book is kept. Its numbers are of their own series, `INV-D-2026-00001` on, which no ordinary invoice ever
  takes; the ordinary series goes on as it was. Print them on a pad of invoice stationery (the company's name,
  GSTIN and address, the buyer's, HSN, quantity, value, tax, place of supply) and keep it at the dispatch desk.
  Issue a new book in January: a book's numbers carry the year they are issued in.
- Use one book at a time, in order, so the series' numbers run as GSTR-1 lists them. A second book is issued
  when the first is used up.
- Keep the logins to the e-invoice portal (IRP) and the e-way bill portal working, with someone who has used
  each by hand, and a printed list of each regular customer's GSTIN, address and the HSN codes and rates of the
  plant's products.

**While it is down.**

- **Dispatch:** each truck leaves on a paper invoice written from the book, in number order, dated the day it is
  written. Generate its IRN and the e-way bill on the portals directly from the paper invoice, and write the IRN
  and the e-way bill number on it. A leaf spoiled while it is written is crossed out and kept, not torn out.
- **Gate:** the gate keeps its paper register (vehicle, time in and out, weighbridge ticket) as it did before the
  system.
- **Stores and the floor:** issue and production slips on paper, signed, with the date.
- **Nothing else** is written from a book: no credit note, debit note, advance or receipt voucher waits on paper.
  They wait for the server.

**When it is back (the same day).**

1. For each paper invoice, in number order: Sales → Invoices → New, the customer, lines and prices exactly as
   written, the date it was written; then **Enter back from paper** with the number on the leaf. It posts with
   that number and that date. Record its IRN as any other invoice's: the signed QR code is checked against what
   was entered, so a typing slip shows up there.
2. Each spoiled leaf: Settings → Downtime books → the book → **Record a spoiled leaf**, the day and why. GSTR-1's
   documents issued (table 13) counts it cancelled in the series.
3. The deliveries for the trucks that left, dated the day they left, tied to their invoices; the gate visits and
   weighings; then the stores and floor slips.
4. Settings → Health: the books agree with themselves, and no ordinary invoice number is missing.

**Drill it before go-live and once a quarter:** on the training copy, stop `web` for an hour during a normal day,
write two invoices and spoil a leaf on paper, bring it back, and enter them back as above. Time it, and write down
what the desk did not know.

## Backups

Every night at `BACKUP_AT` the `backup` container writes one backup as
two files with the same stamp, and deletes those older than
`BACKUP_KEEP_DAYS`:

| file | what is in it |
|---|---|
| `backups/erp_YYYY-MM-DD_HHMM.dump` | the whole database (PostgreSQL custom format) |
| `backups/erp_YYYY-MM-DD_HHMM.media.tar.gz` | every attached file, from the `media` volume |
| `backups/erp_YYYY-MM-DD_HHMM.media.sha256` | each attached file's sha256, as it was backed up |

Neither is a backup without the other: the database says a file is
attached, and only the archive holds it. Copy them together.

**The backups do not hold `ERP_FIELD_KEYS`, on purpose.** The database
keeps each login's second factor sealed with it, and each person's PAN,
bank account number, date of birth, UAN and ESI number (O686), so a
stolen backup signs nobody in and names nobody's money. A restore needs
that key as well. Restored without it (or with a different one), every
enrolled login is told its second factor can no longer be read and is
reset, and **the people's particulars cannot be read at all**: payroll,
the bank file and the PF and ESI returns stop until the key is put back.
There is no other copy of them. Keep a copy of `.env`, or at least that
line, off the machine and apart from the backups, in two places.

To change the key: put the new one first in `ERP_FIELD_KEYS`, the old
one after it, comma-separated; restart; run
`docker compose exec web python manage.py rotate_field_keys`; then drop
the old key and restart again. A login the command names could not be
opened with any key: reset its second factor. A person's particular it
names could not be opened either: do not drop the old key until the
command names none. The log
line for each backup names both files and how many attachments it holds.
Check that it is working:

```sh
ls -lh backups/
docker compose logs backup | tail
```

For a backup right now (before an update, before an import):

```sh
docker compose run --rm backup now
```

**Put the backups on a second disk.** Out of the box they sit in
`backups/` beside the database, on the same disk: they protect against a
bad import or a mistaken deletion, not against that disk failing. Fit a
second disk (or a NAS share), mount it, and point the backups at it in
`.env`; every service that reads or writes them follows:

```sh
sudo mkdir -p /mnt/erp-backups && sudo mount /dev/sdb1 /mnt/erp-backups   # and a line in /etc/fstab
echo "BACKUP_HOST_DIR=/mnt/erp-backups" >> .env
docker compose up -d
```

Even on a second disk they do not survive fire or theft. Copy them off the
premises every day, as below. Having no copy away from the plant is the one
choice that is wrong, and `go_live_check` fails a plant that sends none.

### The copy off the premises, with rclone

The backups hold the whole books and every employee's pay and bank
details, so the copy leaving the plant is encrypted before it leaves.
`rclone` does both: a remote for the storage (Google Drive, Backblaze B2,
an S3 bucket) and a `crypt` remote over it.

```sh
sudo apt install rclone
sudo rclone config        # n: new remote "offsite" for the storage, as its prompts ask
sudo rclone config        # n: new remote "erpvault", type crypt, remote offsite:erp-backups,
                          #    and let it generate both passwords
```

**The crypt passwords are the only way to read the copy.** Keep them
where `ERP_FIELD_KEYS` is kept: off the machine and apart from the
backups. Without them the off-site copy is noise.

**Choose storage in India.** The Companies (Accounts) Rules ask a
company keeping its books electronically to keep a daily backup on
servers physically in India; pick the storage's India region (Mumbai,
Hyderabad or Delhi) when making the `offsite` remote. Confirm the current
wording with the accountant.

The copy runs as a service of its own, `offsite` (deploy/offsite.sh),
after the night's backup (`OFFSITE_AT`, 03:30 by default). It copies the
last two days' backups, asks the far side that the newest arrived, and
writes the time and the file to `offsite/last_copy` beside the backups.
Give it the configuration rclone just wrote, then start it:

```sh
sudo mkdir -p rclone && sudo cp /root/.config/rclone/rclone.conf rclone/
echo "ERP_OFFSITE=yes" >> .env
docker compose --profile offsite up -d
docker compose run --rm offsite now      # one copy now, to see it work
```

`ERP_OFFSITE=yes` tells the application a copy is sent: the Health screen
and the morning checks then list a copy older than thirty hours, and
`check_health` fails. `rclone/rclone.conf` holds the storage's login and
the crypt passwords: readable by root only (`sudo chmod 600`), and kept
off the machine as well, with `ERP_FIELD_KEYS`.

`copy`, not `sync`: a backup deleted here, by accident or by
`BACKUP_KEEP_DAYS`, stays there. Set how long the storage keeps files
in the storage's own settings (a lifecycle rule), or prune by hand.
A night that fails writes `offsite/last_failure` with the reason, and
`docker compose logs offsite` says the same. Once a quarter, fetch one
back (`rclone copy erpvault:<stamp>.dump /tmp/check/`) and prove it as
below.

### Restoring

Restoring replaces the database and the attachments with the backup,
and everything entered or attached since then is lost. Name the `.dump`;
the archive with the same stamp beside it is restored with it.

```sh
docker compose stop web
docker compose run --rm backup restore /backups/erp_2026-10-03_0200.dump
docker compose start web
```

It asks for `yes` before it touches anything, and refuses a file that is
not a readable backup or an archive that is not readable. A dump with no
archive beside it (one taken before attachments were backed up) is
refused too, since the attachments would be left as they are now rather
than as they were; `RESTORE_WITHOUT_MEDIA=yes` restores the database
alone when that is what is meant.

### Proving a backup restores

A backup that has never been restored is a hope, not a backup. Once a
month, the drill:

```sh
docker compose run --rm backup drill
```

It restores the newest backup into a scratch database beside the live
one, checks every attachment in its archive against the manifest, counts
the journal entries and attachments that came back, drops the scratch
database and says how long it took:

```
2027-01-05T10:12:41+0530 erp_2027-01-05_0200.dump restored in 48s: 18432 journal entries, 912 attachments on record, 912 files matched
```

The line is kept in `drills/last_drill`, and the morning checks list a
drill older than 35 days. The time it took is the restore's own: a
restore after a failure takes about that, plus starting the server. The
live database and the attachments are not touched. Once a year, do it
the hard way as well: a fresh machine, the off-site copy, `.env` from
where it is kept, and a full restore as below, timed.

The restore checks every attachment it unpacks against the `.sha256`
manifest before it touches the database or the files, and refuses an
archive that does not match. To check one file by hand against what was
backed up:

```sh
tar -xzOf backups/<stamp>.media.tar.gz ./<path> | sha256sum
grep ' ./<path>$' backups/<stamp>.media.sha256
```

The two counts should agree in kind: as many files in the archive as the
attachments the database lists (more, if old files were replaced). An
archive with none while records say "attached" is a backup that lost
them. `apps/core/tests_backup.py` takes a backup, deletes an attachment
and restores it, on PostgreSQL, with these same scripts.

### Restoring to a moment

The nightly dump alone loses the day: a disk lost at 18:00 loses every
invoice, weighment and receipt since 02:00. So the database also keeps
its write-ahead log (WAL), the record of every change, beside the
backups, and any moment since the oldest kept base backup can be put
back, to the minute.

| where (beside the backups) | what | written by |
|---|---|---|
| `wal/` | every finished WAL segment, 16 MB each | the `db` service, `deploy/archive_wal.sh` |
| `base/erp_YYYY-MM-DD_HHMM/` | a base backup: the database's files, which the WAL replays onto | `backup` each night (`deploy/backup.sh`) |
| `media/` | every attached file, new and changed ones copied every five minutes; one gone from the volume stays until the window passes | `backup` between nights (`deploy/media_copy.sh keep`) |
| `media_versions/<epoch>_<UTC time>/` | the bytes each copy replaced, in a folder named by that copy's time | the same copy |

PostgreSQL finishes a segment when it is full, and at least every five
minutes while anything is written (`archive_timeout=300` on the `db`
service), and copies it to `wal/` at once. A copy that fails (the disk
unmounted, full, a file of that name already there with other contents)
exits non-zero, so PostgreSQL keeps the segment and tries again every
minute; nothing is dropped and nothing is overwritten. The nightly backup
takes a base backup after the dump; the newest `BASE_KEEP` (7) are kept,
and of the WAL, the segment the oldest of them starts from and everything
after it. The attachments are not in the WAL: between nights the `backup`
service copies every new or changed file on the `media` volume into
`media/` every `MEDIA_EVERY` seconds (300), each under a dot-name renamed
into place (`docker compose run --rm backup media` does it at once). A
file changed in place under the same name has its old bytes moved first
into `media_versions/`, in a folder named by that copy's time, so a
restore to an earlier moment gets the bytes that stood then. A file gone
from the volume stays in `media/`, and `media/.gone` records when a copy
first saw it gone (its own date says when it was written, not when it
went). The night's pruning of the base backups prunes these by the same
window: a version replaced, or a file first seen gone, before the oldest
kept base backup finished goes, since no restore can be to a moment
before that; everything a restore since then can want stays. A volume
with no file at all while the copy holds some is refused, not taken for
every attachment deleted (an unmounted volume). The off-site service
sends `wal/`, `base/`, `media/` and `media_versions/` every
`OFFSITE_WAL_EVERY` seconds (300), not nightly.

**What a loss costs, worked from those settings.** A change committed just
after a segment was finished waits up to `archive_timeout` (5 minutes) for
its segment to be finished and archived.

- The database's disk lost: at most **5 minutes**, plus the seconds the
  copy takes. Everything archived is on the second disk. The attachments
  likewise: a file attached in the five minutes before the loss may not
  have been copied yet.
- The whole server lost (fire, theft): the archived segment then waits up
  to `OFFSITE_WAL_EVERY` (5 minutes) for the next copy to start, and is
  safe when that copy ends: at most **10 minutes plus one copy's own
  time**. That is inside the 15 minutes asked for only while the copies
  succeed; the Health screen names a WAL copy older than half an hour.
- The backups' disk lost: nothing; the database runs on. Replace the
  disk, `docker compose restart db` (it makes `wal/` again), and
  `docker compose run --rm backup base` at once: until a new base backup
  exists, nothing can be replayed.

**Room on the second disk.** A segment finished early is still 16 MB: a
plant writing all day archives up to twelve an hour, about 190 MB an hour
or 2.3 GB for a twelve-hour day, so `BASE_KEEP` days need up to 16 GB of
WAL, plus seven base backups (compressed, each smaller than the database).
The attachments' copy is the `media` volume's size (`docker compose exec
web du -sh /app/media`), plus whatever was deleted or rewritten on it in
those `BASE_KEEP` days, which stays until the window passes. Django gives
every upload a new name and rewrites none, so on a plant that deletes no
attachment that is the volume's size again. Check it with `du -sh
backups/media backups/media_versions` beside the volume's own figure.

**After updating to this version** the `db` service restarts with
archiving on (`docker compose up -d`). Take the first base backup at once;
until it exists only the dump can be restored:

```sh
docker compose run --rm backup base
```

The base backup is a replication connection, which the postgres image's
own `pg_hba.conf` does not allow; the `db` service now reads
`deploy/pg_hba.conf`, the image's lines with that one added (the owner,
`erp`, with its password).

**To restore to a moment** (plant time, to the minute; every change
committed at or before it comes back, none after):

```sh
docker compose stop web scheduler backup db
docker compose run --rm --no-deps db /deploy/restore_to_time.sh "2026-12-15 17:30"
docker compose up -d
```

(`backup` too: the restore copies the volume into `media/` before and
after putting the attachments back, and the five-minute copy must not
run beside it.)

`latest` instead of a moment replays everything the archive holds: the
disk under the database lost. It starts a fresh data directory from the
newest base backup finished before the moment, replays the archive to it,
promotes, and says what it restored to, as PostgreSQL said it:

```
restored to 2026-12-16 00:55: erp_2026-12-16_0054 (finished 2026-12-16T00:54:07+0530) and the archived WAL, the last transaction replayed committed at 2026-12-16 00:54:07.551889+05:30; recovery stopping before commit of transaction 733, time 2026-12-16 00:55:01.591133+05:30; now on timeline 2; took 2s
```

It refuses, in words and changing nothing, a moment before the oldest
base backup finished or after the archive's last transaction (it names
that transaction's time; restore to that minute, or `latest`), a moment
not written `YYYY-MM-DD HH:MM`, and a data directory a server is running
on. A data directory that is not empty is emptied only after `yes` (or
`RESTORE_CONFIRM=yes`). The restored database goes on as a new timeline:
the moments after the one restored to stay in the archive, and pruning
removes them only with the base backups that needed them.

**Going back to the history a restore left.** Every restore starts a new
timeline, and the one it left stays in the archive: after a restore to
14:55 made timeline 2, the abandoned 15:00 to 18:00 is still timeline 1.
To see them:

```sh
docker compose run --rm --no-deps db /deploy/restore_to_time.sh timelines
```

```
timeline 1: the first; last transaction 2026-12-16 20:43:01
timeline 2: from timeline 1 at 0/3008770 (before 2026-12-16 20:42:01.779023+05:30); last transaction 2026-12-16 20:43:04
```

A timeline's number is the name of its `.history` file in `wal/`
(`00000002.history` is timeline 2; timeline 1 has none), and the file
says which timeline it left, where, and the moment it was restored to.
Name the timeline after the moment to restore along it instead of the
newest (`latest`, the default):

```sh
docker compose run --rm --no-deps db /deploy/restore_to_time.sh "2026-12-15 17:30" 1
```

So a restore to the wrong moment can be redone forward as well as back:
restored to 14:55 when 16:30 was meant, restore to 16:30 along the
timeline the first restore left. Whatever was written on the newer
timeline in between is not carried across; it stays on its own timeline,
reached the same way. The base backup must lie on the history asked for
(taken on that timeline, or on an older one before the history left it):
the newest such one finished before the moment is used, and the restore
refuses, changing nothing, when none is kept, or when the moment is after
that timeline's last archived transaction.

**The attachments come back with it.** After the database, the restore
puts back into the `media` volume each file as it stood at the moment:
the oldest version in `media_versions/` replaced after the moment, else
the one in `media/`, wherever the volume lacks it or holds other bytes.
It removes nothing. It first copies the volume into `media/` (so bytes
the volume held and the copy did not yet are kept, as the version the
restore replaced), and copies it again after (so the copy records what
was put back, and a second restore finds the right bytes either side of
the first):

```
attachments: 40 files put back into /media as they stood at 2026-12-15 17:30, from the copy beside the backups, last copied at 2026-12-15T17:58:02+0530; none removed
```

A file rewritten between two copies is known to have changed only at the
second: a restore to a moment between the rewrite and that copy gets the
older bytes. That is the same five minutes as above.

So a restore to 17:55 after the disk was lost at 18:00 brings back the
books as at 17:55 and every scan attached up to the last five-minute copy
before the loss, 17:58 here. What it can still miss is a file attached in
the at most five minutes between that copy and the loss: its record is
back if it was attached before 17:55, and the file is not (on the server
lost whole, also the five minutes until the next off-site copy). A file
attached between 17:55 and the copy comes back too; no restored record
names it, and it does no harm. The `db` service mounts the `media` volume
for this alone. The restore refuses, changing nothing, when there is no
`media/` beside the backups or no volume to put it into;
`RESTORE_MEDIA=no` restores the database alone.

**The drill.** `deploy/pitr_drill.sh` proves all of it on a scratch
cluster of its own, never the plant's: it writes rows at t1, takes a base
backup with `backup.sh`, writes rows at t2, notes the next minute, writes
rows at t3, finishes the segment, stops the cluster and deletes its data
directory, asks for a moment before the base backup and one after the
archive (both refused), restores to the noted minute and counts. It then
writes a row on the new timeline and goes back along timeline 1 to a
second minute, after rows written at t3 and before t4. A file is attached
after the base backup and copied beside the WAL (`backup.sh media`), and
the attachments are deleted with the data directory: the first restore
must bring them back. The second file is rewritten in place under its
name after the first moment and copied again: the first restore must
bring back its bytes before the rewrite, and the way back along
timeline 1 to the second moment the rewrite's. On the
development machine (16 December 2026, PostgreSQL 16, a 3 MB cluster) the
drill took 2 minutes 5 seconds, most of it waiting for the two minutes,
and each restore 1 second or less: t1 100 rows and t2 100 rows back, t3
none, both attached files back (2 put back), timeline 2, and the restored
server archiving again; then along timeline
1, t3 100 rows back and neither t4 nor timeline 2's row, timeline 3. Run
it on any machine with
PostgreSQL 16's server binaries, as root:

```sh
sudo deploy/pitr_drill.sh /var/tmp/pitr-drill
```

The plant's own restore takes longer, by the size of its base backup and
the WAL of the day replayed onto it: that time is measured on the cold
spare, below, not here.

**The plant's first run of the versions and the pruning** (O704, O705,
O706: proved by the drill and the shell tests, never yet run in Docker).
After `docker compose up -d`:

- `docker compose run --rm --entrypoint sh backup -c 'command -v comm
  awk cmp find sort'` and the same with `--no-deps db` print five paths
  each: the copy, the pruning and the restore use them.
- Ten minutes later, `docker compose logs backup | grep ATTACHMENTS`
  prints nothing, and `backups/media/.gone` and `backups/media_versions/`
  exist (both may be empty).
- After the next night, `docker compose logs backup | grep -i prun`
  shows no `ATTACHMENTS PRUNING FAILED`.
- Once a version exists, `rclone lsd erpvault:` lists `media_versions`.
- `docker compose exec web python manage.py check_health` prints its
  `WAL archive` line with no "cannot tell" (it reads
  `pg_postmaster_start_time()` as the application's role, which anyone
  may call).

**The cold spare.** A second machine, kept off and away from the server,
with Docker, this repository at the same version, the images pulled
(`docker compose pull && docker compose build`), and `.env` and
`rclone/rclone.conf` from where they are kept (with `ERP_FIELD_KEYS`).
Once a quarter, rehearse on it and write down how long it took:

```sh
rclone copy erpvault:base backups/base && rclone copy erpvault:wal backups/wal
rclone copy erpvault:media backups/media && rclone copy erpvault:media_versions backups/media_versions
docker compose run --rm --no-deps db /deploy/restore_to_time.sh latest
docker compose up -d && docker compose exec web python manage.py check_health
```

Then stop it again. The day the server is lost, the same three lines make
the spare the server.

**Is it working.** The Health screen's morning checks list "The
database's changes are not reaching the WAL archive", `check_health`
prints a `WAL archive` line, and `go_live_check` fails a plant without
archiving. Each asks PostgreSQL itself, as the application's own role
(no `pg_monitor`): `pg_stat_archiver` for failures, and the last
checkpoint (`pg_control_checkpoint()`) to date the oldest change not yet
archived, against where the archive's WAL ends (the newest segment in
`wal/`, which the `db` service makes listable). A failure since the last
success is red at once. A change written before a checkpoint is red once
it has waited longer than archiving that works lets it: its segment
finished within `archive_timeout` (5 minutes) and copied within a margin
of 5 more, so 10 minutes after that checkpoint began, or 5 when the
segment was already finished; with two whole segments waiting and
nothing archived for 10 minutes, it is red whatever the newest checkpoint
says. A quiet night is not red, and neither is the first posting after
it while its segment waits its five minutes, nor a quiet night after a
restart: the shutdown's own checkpoint is archived only with the next
write, so a checkpoint from before the server started dates nothing
unless whole segments finished before the shutdown are still waiting. Archiving that stops while
the plant writes reads red within about 20 minutes. So is no base backup
in the last day, no copy of the attachments beside the WAL in the last
half hour (`docker compose logs backup | grep ATTACHMENTS` says why), and,
where a copy leaves the plant, no WAL copy in the last half hour.
`docker compose logs db | grep archive_wal` says why a copy failed.

Where `wal/` cannot be listed from the web container (it is, once the
`db` service has started with `deploy/db_start.sh`, which makes it 755)
and the last file archived is not a segment of the current timeline (a
base backup's `.backup` file, or a `.history` file after a restore), the
end of the archive is unknown and the newest checkpoint cannot date the
wait (O704). The check then goes by that file's own time: with the
server up since before it, nothing of the timeline archived 20 minutes
after it is red, writes or not, since the checkpoint that a base
backup's end or a restore forces is archived within that when archiving
works. Restarted since, a checkpoint after the start says "cannot tell"
until it has waited 15 minutes, then red. On "cannot tell", look at the
archive itself: `docker compose exec db ls -lt /backups/wal | head`
names the newest segment and when it was written, and `docker compose
logs db | grep archive` says whether copies are failing or hanging.
`ERP_WAL_ARCHIVE=yes` (set by the compose file) says the plant archives;
on SQLite the check says it does not apply.

## Load

Every posting takes one row first, the company's numbering row, and holds
it until it is saved (docs/HANDOFF.md, O257). Two postings at once take
turns; a long one, such as a pay run or a plan, holds every other posting
for its length. The floor keeps working through it: a station asking its
scale, and every screen reading a list, takes no such row. What waits is
the next posting: a roll weighed, a delivery, a scale's reading.

Two settings in `.env` decide how that waiting looks:

| setting | default | what it does |
|---|---|---|
| `DATABASE_LOCK_TIMEOUT` | `10s` | how long a posting waits behind another before the person is told "The books are busy... try again in a minute", with nothing saved. PostgreSQL counts it for each lock it waits for, and a posting behind another that is waiting too waits twice (for its place in the queue, then for the row): up to 20 seconds. Without a limit each waiting request held one of the workers below for as long as the long posting ran, and three of them left nothing to answer the stations. |
| `WEB_CONCURRENCY` | `9` | how many requests are answered at once (gunicorn's workers): twice the server's four cores and one. Each takes about 125 MB of memory. |

### The load test, before the books go live

On the plant's server, with the demo plant loaded or a restored copy
(never the live books: it issues three API keys, revoked when it ends,
gives one person a new station PIN and posts scale readings):

```sh
docker compose exec web python manage.py load_test --scratch
```

For three minutes six stations ask their scale once a second, twelve
office screens read a list every three seconds and three scale bridges
post a reading every five, and for a minute in the middle the numbering
row is held as a pay run holds it. It prints, for each kind of request
before, during and after the hold, the median, the slowest in twenty and
the slowest, then a verdict, and exits 1 if any line of it fails:

- the stations and screens kept answering while the row was held (19 in
  20 within one second and two);
- every posting behind the held row was answered, saved or "busy",
  within twice the lock timeout and five seconds;
- nothing failed on the server and nothing went unanswered.

`--stations`, `--readers`, `--writers`, `--hold` and `--seconds` change the
load: set them to the plant's own floor (how many stations, how many
people at a screen at once) and to the longest posting it runs. On this
code's build machine, with the demo plant and the defaults, it measured:

| for the minute the row was held | stations' polls | screens' reads | postings behind it |
|---|---|---|---|
| 3 workers, no lock timeout (before g111) | 33 answered, the slowest in 55.5s | 30, the slowest in 55.4s | 3, the slowest 59.0s, holding every worker |
| 3 workers, 10s lock timeout | 95, the slowest in 6.6s | 151, the slowest in 6.7s | 13: 10 told busy, the slowest 20.0s |
| 9 workers, 10s lock timeout (the defaults) | 360, the slowest in 0.05s | 240, the slowest in 0.06s | 13: 10 told busy, the slowest 20.0s |

(15 December 2026: the demo plant on PostgreSQL 16, four cores shared with a test run. Every request before and
after the hold was answered within 0.3s; nothing failed on the server in any of the three.)

A failed line says what to change. Stations or screens slow while the
row is held: more workers (`WEB_CONCURRENCY`), if memory allows. Postings
left hanging: a lock timeout is not set. Every posting during a pay run
told "busy": that is the trade, and the pay run is posted when the floor
posts least. A station's PIN sign-in does not wait for it: it is held apart
from other guesses at the same station only, not behind the numbering row
(O693).

### Is it keeping up

The database writes to its log every wait on a lock longer than a
second, and every statement longer than two:

```sh
docker compose logs db | grep -E "still waiting|duration:"
```

and the application logs each request it told "busy":

```sh
docker compose logs web | grep "Turned away behind a held row"
```

What took the database's time, once the counting is switched on (once,
after the first start):

```sh
docker compose exec db psql -U erp -c "CREATE EXTENSION IF NOT EXISTS pg_stat_statements"
docker compose exec db psql -U erp -c "SELECT calls, round(total_exec_time) AS ms, left(query, 80) FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 15"
```

## Updating to a new version

A version is a tag (`v2027.01.05`): a tip the full release gate passed,
named in the tag's message. Update to a tag, never to a branch:

```sh
docker compose run --rm backup now
git fetch --tags
git checkout v2027.01.05
docker compose up -d --build
docker compose logs -f web
```

Database changes apply by themselves when `web` starts. If anything
looks wrong afterwards, restore the backup you just took, check out the
previous tag (`git tag --sort=-creatordate | head` lists them), and
rebuild. A version whose tag message says "hotfix lane" passed the
one-hour gate only; the next version is the full gate's.

### A database built before the squash

The squash of 2026 (O879) replaced every app's migration history with a few
fresh migrations. Each names the old migrations it stands for, so a database
that ran every old migration counts each fresh one as already applied, and
updating it past the squash migrates nothing.

A database that stopped part-way through the old history, at a version older
than the last one before the squash, would be half-applied. Its migrate is
refused instead, before anything runs (check core.E879, and the migrate command
itself when checks are skipped), so `web` does not start, and the message names
this section and the tag `pre-squash-2026`: the last commit with the old
history, tagged when the squash was made. Bring the database to that tag first,
then update:

```sh
docker compose run --rm backup now
git fetch --tags
git checkout pre-squash-2026                     # the last commit with the old history
docker compose up -d --build                     # migrates to the end of the old history
git checkout <the version you are updating to>
docker compose up -d --build                     # the squash: nothing to migrate
```

A backup taken before the squash restores the same way: restore it at
`pre-squash-2026`, then update.

Move data between a database built before the squash and one built after it
only with `pg_dump` and `pg_restore` (as `backup now` and `backup restore` do),
never with `COPY` or `INSERT` without a column list: the two histories make the
same columns in a different order in about 200 tables.

## Going back to the old system

If the pilot fails, the plant goes back to its old system with the balances, open items and stock as they
stand on the day it leaves. Nothing else is migrated back: what happened here before that day stays here,
for the auditors.

**Who decides.** The owner, in writing, naming the last day this system is the books (the *exit day*).
Nobody else starts it: from the morning after, every posting belongs in the old system.

**On the exit day.** Post everything dated on or before it: the day's deliveries, receipts, invoices,
bills and payments. Apply every receipt and payment to its invoices or bills, and settle every credit or
debit note: money on account and an open note go back in no file, so the export refuses while any is
open. Then, after the day has closed:

```bash
docker compose run --rm --user root web python manage.py export_for_exit /app/imports/exit-2027-03-31 --as-of 2027-03-31
```

The files land in `imports/exit-2027-03-31/` beside the compose file (the container sees `imports/` as
`/app/imports/`, as the go-live import did).

It reads everything as at the close of that day, in one read-only snapshot (the plant may go on working
while it runs; nothing it posts after the day is in the files), and writes nothing to the database. The
directory must be new or empty. It writes, in the import's own columns (docs/IMPORT.md):

| File | What it is | Load it in the old system as |
|---|---|---|
| `parties.csv`, `items.csv` | Every active party and item, and any other an open item names. No PAN or bank details: those go back by hand. Employees are not in the export. | Masters, first |
| `opening_balances.csv` | The trial balance at the day, but the receivable, payable and stock, which come as documents; the opening-balance account carries what those documents put on it, so the file balances | Opening balances, dated the exit day |
| `open_invoices.csv`, `open_bills.csv` | Each document with anything due, at what is due, in its currency, with the rate it was booked at | Open receivables and payables |
| `opening_stock.csv` | Quantity and value by item, warehouse, bin and batch with its expiry, from the stock ledger | Opening stock, against the opening-balance account |
| `open_sales_orders.csv`, `open_purchase_orders.csv` | What is still to ship and to receive on each confirmed order | The order book |
| `totals.txt` | The trial balance's debit and credit totals, receivables, payables and stock value, from the ledger and worked out again from the files | Keep with the files; tick each figure off in the old system after loading |

The command reads the files back and foots them to the ledger. Where they disagree it leaves only
`totals.txt`, says where in words, and exits non-zero: fix what it names (usually an unapplied payment,
an open note, or stock posted after the day it is dated) and run it again into an empty directory.
`totals.txt` also names the balances the old system takes as balances but this system brings in another
way (goods received not billed, the fixed-asset register), and any stock cost carried past four places.

**Afterwards.**
- Keep the old system's licence live for 12 months from the exit day, whatever the old vendor offers,
  so the files can be loaded again if a load goes wrong and the old system can be read back.
- This system stays up, read-only, for the auditors: take every role but read-only ones away
  (Settings, Logins), close every period up to the exit day, stop the scheduler (`ERP_SCHEDULER` off in
  `.env`), and keep the backups (Backups, above) for as long as the books must be kept.
- Keep the export directory, `totals.txt` signed by the controller, with the books of the exit year.

## Day to day

| to | run |
|---|---|
| see whether everything is up | `docker compose ps` |
| read the application's log | `docker compose logs --tail 200 web` |
| restart the application | `docker compose restart web` |
| run a command (MRP, an import) | `docker compose run --rm web python manage.py <command>` |
| check the books agree and the server is well | `docker compose run --rm web python manage.py check_health` |
| open a database prompt | `docker compose exec db psql -U erp` |

## What it does not do

- It sends no email until a mail server is set up (see "Email").
- It files nothing with the GST portal. GSTR-1, GSTR-3B and ITC-04 are
  prepared for review and filing by whoever files today. E-invoice and
  e-way bill payloads are produced for upload; the system does not
  connect to the IRP or the e-way bill portal.
- It takes advances (down payments from customers, prepayments to
  vendors) without GST. That is right for goods. An advance for a
  service, such as job work, owes GST when it is received; until that
  is built, raise the tax on a separate invoice.

## Security notes

`python manage.py check --deploy` reports two warnings, both left on
purpose:

- `SECURE_HSTS_INCLUDE_SUBDOMAINS` is off. Turning it on would force
  HTTPS on every other site under the company's domain, which may not
  all have it.
- `SECURE_HSTS_PRELOAD` is off. Preloading is very hard to undo.
