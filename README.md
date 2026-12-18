# Kentucky Invasive Carp Centralized Database (KICCD)

KICCD is a Django application for entering, exploring, and summarizing data from
long-term invasive carp research in the Ohio, Cumberland, and Tennessee river
basins. Field technicians and partner staff record sampling and fishing data;
biologists use the results, tables, and charts to support analysis and annual
reports.

The application uses a PostgreSQL database. The production application and
database are hosted on Railway, with changes maintained in this GitHub
repository. A separate local copy of the database is used for development.

## What the application does

- **Agency sampling:** record sampling sites, field efforts, individual catch,
  and age-and-growth data; review recent and filtered records, length
  distributions, and length-at-age results.
  Effort summary cards can be filtered by year, season, month, project, basin,
  and pool across all events. The page initially shows the 50 most recent
  events; applying a filter shows all matches. Results are ordered by date
  descending, crew leader's displayed last name, and run/net number.
  The CSV download includes event details and individual catch records for the
  displayed events, including events without catches, and shows the crew
  leader's displayed last name. Text that could be
  interpreted as a spreadsheet formula is prefixed with an apostrophe.
  Expand an effort and select View Catch to inspect its individual records;
  staff with catch-change permission can open records in the admin editor.
  Staff with event-change permission can open the effort itself in admin.
- **Contract fishing (CF):** enter individual or batch fishing efforts, catch,
  fishing sites, and fish subsamples; review filtered reports, monthly charts,
  and daily catch rates.
- **Invasive Carp Harvest Program (ICHP):** enter commercial fisher reports,
  harvest and effort data, plus agency-observed ride-along (RA) efforts and
  catches; review filtered reports and monthly harvest weights.
- **Sites and reference data:** manage and look up projects, species, gear,
  fishers, observers, crews, basins, pools, tributaries, and other reference
  records. Sampling sites can be associated with multiple projects.
- **Maps and exports:** display sites and geographic boundaries using Mapbox
  and GeoJSON endpoints. Some tables and charts support copying or exporting
  results; filtered site tools include CSV, KML, and GPX exports.

Available operations depend on the page and the user's permissions. Reports
and estimates should be reviewed against the underlying data and the relevant
scientific methods before use in official reporting.

## Architecture

| Component | Implementation |
| --- | --- |
| Web application | Django 5.2, server-rendered templates, forms, and JSON endpoints |
| Database | PostgreSQL, accessed through Django's ORM and `psycopg2` |
| Front end | JavaScript, Bootstrap, DataTables, Plotly, ApexCharts, and Mapbox GL JS |
| Static assets | Django staticfiles and WhiteNoise; some libraries are loaded from external CDNs |
| Production entry point | Gunicorn via `Procfile`; WSGI application in `myproject.wsgi` |
| Optional desktop launcher | `desktop_launcher.py` starts Waitress locally and opens a pywebview window |

Important paths:

```text
myproject/                 Django settings, root URLs, WSGI and ASGI entry points
kiccd_app/models.py        Database models and some data/calculation logic
kiccd_app/forms.py         Entry and batch forms
kiccd_app/views.py         Page views, reports, calculations, and JSON endpoints
kiccd_app/urls.py          Application routes
kiccd_app/admin.py         Django admin configuration
kiccd_app/migrations/      Django schema migration history
kiccd_app/templates/       HTML templates
kiccd_app/static/          Application and vendored static assets
kiccd_app/tests.py         Django tests
.env.example               Environment variable template, not real credentials
requirements*.txt          Pinned application, production, and development dependencies
```

### Data relationships and conventions

The application models separate agency sampling (`IcEvent` / `IcCatch`),
contract fishing (`CfEvent` / `CfCatch`), ICHP fisher reports (`IchpEvent` /
`IchpCatch`), and ICHP ride-alongs (`RaEvent` / `RaCatch`). Events refer to
sites and other lookup records, and catches refer to events. Subsamples and
age-and-growth records store individual fish measurements.

Many event and measurement saves look up a matching date in the `Dates`
reference table. Some calculations also depend on existing reference data and
subsamples; catch records may use subsample-derived or estimated values. The
three catch-list refresh actions update recent records' subsample means and
require the respective change permission. Review the model and view logic
before changing these calculations or interpreting their results.
For agency sampling, the entry form requires the end time to be later than the
start time on the same day. If effort is omitted and both times are supplied,
the model calculates effort in minutes.

Geographic boundaries and river-mile points are stored in JSON fields and
exposed by application endpoints. Mapbox maps and location tools need a
working token and network access. The repository alone does not provide a
complete, populated research database.

## Local development

### Prerequisites

- Python 3.12.10 is specified in `runtime.txt`.
- A running PostgreSQL instance and a **separate local development database**.
  The existing local duplicate may be used if the developer is authorized to
  access it. Treat research data and backups according to project policy.
- A Mapbox token for map features.
- Windows PowerShell for the commands below. Equivalent virtual-environment
  activation and copy commands can be used on other platforms.

### Install

From the repository root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r requirements-dev.txt
Copy-Item .env.example .env
```

`requirements.txt` contains the application and desktop dependencies;
`requirements-prod.txt` contains the web deployment dependencies, and
`requirements-dev.txt` adds testing and development tools.

### Configure

Edit the new `.env` file locally. At minimum, set a unique `SECRET_KEY` and a
`DATABASE_URL` pointing to the **local** database. Generate a development key,
for example, with `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`.
Use an authorized local PostgreSQL account and URL-encode special characters
in the username or password.

For plain HTTP on localhost, the following illustrates the relevant settings;
replace the placeholders with local values:

```dotenv
SECRET_KEY=replace-with-a-generated-development-key
DATABASE_URL=postgresql://local_user:local_password@localhost:5432/local_kiccd
DATABASE_SSL_REQUIRE=False
DJANGO_DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1
MAPBOX_TOKEN=replace-with-a-mapbox-token
SECURE_SSL_REDIRECT=False
SESSION_COOKIE_SECURE=False
CSRF_COOKIE_SECURE=False
SECURE_HSTS_SECONDS=0
SECURE_HSTS_INCLUDE_SUBDOMAINS=False
SECURE_HSTS_PRELOAD=False
CSRF_TRUSTED_ORIGINS=
```

These settings are for local HTTP only, not production. The sample file uses
production-oriented HTTPS defaults; without the local overrides, requests may
redirect to HTTPS or secure cookies may not work over HTTP. Browsers can also
cache HSTS settings for a host.

Environment variables already present in the process take precedence over
`.env`. If `DATABASE_URL` is absent, settings fall back to hard-coded local
PostgreSQL connection values. Set it explicitly to avoid connecting to an
unintended database. Never commit `.env`, credentials, database dumps, or
private research data.

Other supported settings include `SECURE_BROWSER_XSS_FILTER`,
`SECURE_CONTENT_TYPE_NOSNIFF`, and `X_FRAME_OPTIONS`; see
[`myproject/settings.py`](myproject/settings.py) and [`.env.example`](.env.example)
for defaults and the complete configuration.

### Prepare and run

1. Confirm that `DATABASE_URL` points to the intended local database. An
   existing database copy may already have migration history: inspect it
   before applying changes.
2. Run the Django system check and inspect migration state:

   ```powershell
   python manage.py check
   python manage.py showmigrations
   ```

3. If appropriate for the local database, apply pending migrations:

   ```powershell
   python manage.py migrate
   ```

   Migrations create or change schema; they do not populate the research,
   date, geographic, and other lookup data required for realistic workflows.
   Coordinate an approved local database copy or reference-data provisioning
   rather than assuming a fresh database is ready for data entry.
4. If the local database does not already have a suitable administrator,
   create one with `python manage.py createsuperuser`. Manage users, groups,
   and permissions at `/admin/`.
5. Start the development server:

   ```powershell
   python manage.py runserver
   ```

   Open `http://127.0.0.1:8000/`. Do not use the development server for
   production. The optional desktop launcher can be started with
   `python desktop_launcher.py` and uses `localhost:8000`; it shares the same
   settings and database configuration.

## Authentication and permissions

The landing page offers registration and login. Registration attempts to add
new users to an existing Django group named `Default Users`; it does not create
that group or its permissions. Administrators must configure the group and
assign permissions appropriate to the deployment.

Many data-entry views require login and check model-specific add permissions;
some list views also require model view permissions. However, access controls
are **not uniform across all routes**: for example, the sample-site list,
several recent-event and lookup pages, and several geographic endpoints are
not decorated with `login_required`. Do not assume that every page or endpoint
is private simply because the application has a login screen. Review the
actual views and deployment access controls before exposing data.

## Tests and checks

```powershell
python manage.py check
python manage.py test kiccd_app
```

The current tests cover login errors, fisher-entry and catch-list permissions,
sample-site project associations, and project-filtered site lookup/GeoJSON behavior.
They do not cover every workflow or calculation.

Django's test runner creates and destroys a separate PostgreSQL test database.
Use a local development connection whose user has the necessary test-database
privileges; never point test configuration at Railway or another shared
database. Confirm the target and permissions before running tests. A
`manage.py check` alone is not an end-to-end database or deployment test.

When changing models, inspect generated migrations, test them against an
appropriate local copy, and coordinate backups and deployment before applying
them to production. Changes to reference data or calculations can affect
historical summaries.

## Deployment notes

- Railway hosts the application and PostgreSQL database. The checked-in
  `Procfile` starts Gunicorn bound to Railway's `PORT`. Repository commits are
  used to deliver updates; verify the Railway service's actual build, deploy,
  migration, and static-file configuration before releasing.
- `requirements-prod.txt` includes the dependencies for the web application;
  desktop-only dependencies are in `requirements.txt`. Verify which
  requirements file the Railway build actually installs.
- Configure secrets and `DATABASE_URL` in the hosting environment, not in
  source control. Set `DJANGO_DEBUG=False`, restrict `ALLOWED_HOSTS`, configure
  HTTPS `CSRF_TRUSTED_ORIGINS`, and use appropriate secure-cookie, HTTPS,
  HSTS, and database SSL settings for the deployment. Review Django's
  deployment checklist and proxy configuration.
- WhiteNoise uses compressed manifest static storage; ensure the deployment
  collects static files when appropriate. Neither the checked-in `Procfile`
  nor the application settings establish an automatic migration or
  `collectstatic` step.
- Before applying production migrations or changing production data, confirm
  the target, take a verified backup, review the migration and rollback plan,
  and coordinate the release. A local duplicate is not a substitute for a
  current, restorable production backup.

## Troubleshooting

- **HTTPS redirect or missing session on localhost:** check the local SSL,
  secure-cookie, and HSTS settings above and any cached browser HSTS policy.
- **Database connection or unexpected database:** inspect the source of
  `DATABASE_URL` without sharing credentials; process environment variables
  override `.env`. Check PostgreSQL availability and database permissions.
- **Missing matching date or empty selection lists:** verify the local
  database contains the necessary date and reference records.
- **Maps do not load:** verify the Mapbox token, token restrictions, external
  network access, and browser console; geographic layers also require their
  corresponding database records.
- **Access denied:** check the user's group and model permissions and the
  specific view. Registration alone does not configure permissions.
