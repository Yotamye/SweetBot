# SweetBot

SweetBot is a local glucose dashboard for CareLink Personal PDF exports. It stores reports, meals, photos, profiles, and chat history on the server. Sign in with the same account to see your data on the Mac and iPhone.

## Run locally

On this Mac, run `./start.command` from the SweetBot folder. The launcher can use the Python runtime bundled with Codex.

The launcher watches Python, HTML, CSS, JavaScript, and `.env` files. It restarts SweetBot after you save a change and keeps your original launch options. Refresh an open browser tab when you want it to load interface changes.

To follow the server logs from another Terminal window, run `tail -F .logs/sweetbot.log` from the SweetBot folder. The log records request routes, response statuses, and AI request timing. The launcher terminal also shows startup and restart messages.

If that runtime is unavailable, install Python and set up the project environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./start.command
```

Open [SweetBot](http://127.0.0.1:8765) and choose **Import PDF**. The app starts with illustrative data. The server listens on loopback. Sign in, then import PDFs into your account.

Use **Language** in the sidebar to switch between English and Hebrew. SweetBot saves the choice on your account and uses it for new meal photo estimates. Your saved entries and original PDFs keep their original text.

## Open SweetBot on another device

Use the same public HTTPS address in a desktop or mobile browser. Anyone who can reach the address can create an account. Sign in with the same account on each device to see your data. On an iPhone, you can also use **Share → Add to Home Screen**.

## Meal history

Open **Meals** and select **Add meal**. Enter a meal name and when you ate, then optionally attach a photo, add ingredients and portions, or enter nutrition totals. When a JPEG has an embedded capture time, SweetBot uses it to fill the time on a new meal unless you already edited that field.

SweetBot stores your meal entries in PostgreSQL and keeps the photo files in private server storage. Use **View glucose** on a meal to see the imported glucose chart from 30 minutes before until two hours after you ate. Meals in a selected date range also appear on the imported glucose timeline.

## Meal agent and profile

Use **Profile** to save age, height, weight, the insulin-to-carb ratio recorded in your care plan, your pump and sensor models, and care notes. SweetBot keeps these details on your account. SweetBot uses the profile as a reference.

**Meal agent** uses an optional OpenAI connection to estimate nutrition from up to five photos of the same meal. Put your key in the `.env` file in the SweetBot folder:

```dotenv
OPENAI_API_KEY=
```

Paste the key after `=` and save. SweetBot reloads automatically if it was started with `./start.command`. An API key already set in the server's environment takes precedence.

Photo estimates default to GPT-6 Luna with reasoning effort set to `none`. An `OPENAI_MODEL` value in the server's environment overrides the default model.

When you select **Estimate nutrition**, SweetBot sends resized JPEG copies without embedded metadata. Review the suggested foods, portions, and nutrition, then choose **Continue to meal log** to edit and save the meal with the first photo. Use your pump’s bolus tool and diabetes care plan for dose and timing decisions.

Open **Chat** to ask questions about food or attach up to five photos to a message. Conversations are saved on your account and are available after reload. **Save photo to Meals** opens an editable meal entry with the first attached photo and any available nutrition estimate. Select **Save meal** to add it to your browser’s meal history. You can also save a photo directly from the attachment preview before sending it.

## Supported data

- The importer was developed against an English MiniMed 780G / Simplera export in US Letter landscape format.
- Glucose summary estimates use the reconstructed chart readings stored for the selected report.
- Daily Review supplies glucose readings and plotted pump events. Weekly Review supplies glucose for days without a readable Daily Review trace. Missing intervals stay blank, and ambiguous event labels are skipped.
- Reports lists the source sections and retains the original PDF. Logbook, Meal Summary and Sensor & Meter Overview are visible in the original report.
- The app reads date and time as printed in the report. Automatic CareLink sync and raw CSV import are future work.

Press Ctrl+C in the terminal to stop the local server.

## Supabase database setup

Create a Supabase project and copy its PostgreSQL connection URI from **Connect**. Set `DATABASE_URL` in your private `.env` or deployment environment. On Vercel, use Supabase's **Transaction pooler** connection string with TLS enabled (`sslmode=require`). Keep it in server-side environment variables. For local development, point `DATABASE_URL` to a PostgreSQL 17 instance instead.

```sh
python -m pip install -r requirements.txt
python -m database
```

The migration creates a fresh `sweetbot` schema for accounts, reports, meals, and chat. It is separate from Supabase's public API schema. The migration command accepts a new or existing SweetBot PostgreSQL database and records completed scripts. Add future changes as new numbered SQL files in `migrations/`.

Run unit tests with `python -m unittest discover -s tests -v`. To run the integration tests too, set `DATABASE_URL` for a disposable PostgreSQL database and run `SWEETBOT_TEST_POSTGRES=1 python -m unittest discover -s tests -v`.

Open SweetBot and select **Create an account**. For terminal setup, run `python -m persistence your-account --timezone Asia/Jerusalem`.

## Build and publish a container

From the SweetBot folder, build an ARM64 image for an Oracle Ampere VM. On the Mac with Podman, use `/opt/podman/bin/podman` in place of `docker`.

```sh
docker build --platform linux/arm64 -t ghcr.io/yotamye/sweetbot:postgres-local .
```

To publish a build, use a new version tag and push it to GHCR with a GitHub personal access token **(classic)** with `write:packages`. The existing 0.1.x images use the former MySQL backend.

Create a private `.env.deploy` with `DATABASE_URL` and `SWEETBOT_PUBLIC_URL`. Set `OPENAI_API_KEY` to enable the meal analyzer and chat. The build context excludes credentials, PDFs, photos, and database files.

```sh
docker run -d --name sweetbot --restart unless-stopped \
  --env-file .env.deploy \
  -p 127.0.0.1:8765:8765 \
  -v sweetbot-files:/var/lib/sweetbot \
  ghcr.io/yotamye/sweetbot:postgres-local
docker logs -f sweetbot
```

The container applies PostgreSQL migrations on startup. The volume keeps uploaded files and server logs across replacements when using local file storage. Files default to `.data/files` outside Docker. Back up the PostgreSQL database and its corresponding files separately.

## Serve SweetBot over public HTTPS

Point the app's DNS name at the VM and use a reverse proxy to terminate HTTPS. Keep the container's published port on `127.0.0.1` as shown above. Allow incoming traffic to ports 80 and 443 at the VM firewall and cloud firewall. Keep the app's backend port off the public network.

For example, configure Caddy on the VM using your actual hostname, matching `SWEETBOT_PUBLIC_URL`:

```caddyfile
sweetbot.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

Caddy preserves the hostname and obtains a certificate once DNS points to the VM and its HTTP and HTTPS ports are reachable. For a non-container deployment, set the same environment variable or run `./start.command --public-url https://sweetbot.example.com`.

## Vercel Python deployment

Vercel loads `server.py` using Python 3.12. Set the Supabase transaction-pooler `DATABASE_URL` in Vercel, or connect Supabase through the Vercel Marketplace to use its `POSTGRES_URL`. Run `python -m database` with the hosted connection string before serving traffic. Vercel's generated deployment hostname works with its system environment variables. Set `SWEETBOT_PUBLIC_URL` to the full HTTPS origin when using a custom domain.

Create a private `sweetbot-files` bucket in the connected project's Supabase Storage dashboard. The Vercel Marketplace integration supplies the server-side `SUPABASE_URL` and `SUPABASE_SECRET_KEY`. Set `SWEETBOT_SUPABASE_BUCKET` if you use a different bucket name. For Supabase Storage outside Vercel, set all three variables in the app environment. Keep the bucket private and the secret key on the server. The browser uploads directly with signed URLs, then sends file IDs to SweetBot for processing. Saved PDFs download with signed URLs after an ownership check.

You can also configure a private S3-compatible bucket using these server-side variables:

```dotenv
SWEETBOT_S3_BUCKET=your-private-bucket
SWEETBOT_S3_ENDPOINT=https://your-account-id.r2.cloudflarestorage.com
SWEETBOT_S3_REGION=auto
AWS_ACCESS_KEY_ID=your-bucket-access-key
AWS_SECRET_ACCESS_KEY=your-bucket-secret
```

For S3-compatible buckets, allow the app origins to send `PUT` requests with `Content-Type` and `x-amz-meta-sweetbot-owner` headers. Add a one-day expiration rule for the `staged-uploads/` prefix to clean up abandoned uploads.
