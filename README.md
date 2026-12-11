# SweetBot

SweetBot is a local glucose dashboard for CareLink Personal PDF exports. It stores reports, meals, photos, profiles, and chat history on the server. Sign in with the same account to see your data on the Mac and iPhone.

## Run locally

On this Mac, run `./start.command` from the SweetBot folder. The launcher can use the Python runtime bundled with Codex.

The launcher watches Python, HTML, CSS, JavaScript, and `.env` files. It restarts SweetBot after you save a change and keeps your original launch options. Refresh an open browser tab when you want it to load interface changes.

To follow the server logs from another Terminal window, run `tail -F .logs/sweetbot.log` from the SweetBot folder. The log records request routes, response statuses, and AI request timing. The launcher terminal also shows startup and restart messages.

If that runtime is unavailable, install Python and set up the project environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-db.txt
./start.command
```

Open [SweetBot](http://127.0.0.1:8765) and choose **Import PDF**. The app starts with illustrative data. The server listens on loopback. Sign in, then import PDFs into your account.

Use **Language** in the sidebar to switch between English and Hebrew. SweetBot saves the choice on your account and uses it for new meal photo estimates. Your saved entries and original PDFs keep their original text.

## Open SweetBot on an iPhone

Use Tailscale Serve to give the Mac-hosted app a private HTTPS address. Install and sign in to Tailscale on the [Mac](https://tailscale.com/docs/install/mac) and [iPhone](https://tailscale.com/docs/install/ios). The iPhone's account must have access to the Mac under your Tailscale network's rules.

1. On the Mac, run `tailscale serve --bg 8765` and follow the HTTPS setup prompt if it appears. Copy the HTTPS address it prints. If the command is unavailable with the Mac App Store version, run `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg 8765`. [Tailscale CLI on Mac](https://tailscale.com/docs/reference/tailscale-cli?tab=macos)
2. Stop the previous SweetBot instance, then run the command below from the SweetBot folder. Replace the example address with your Serve URL.

   ```sh
   ./start.command --phone-url 'https://your-mac.your-tailnet.ts.net'
   ```

3. Open the Serve URL in Safari on the iPhone. If you want to use it from the Home Screen, use **Share → Add to Home Screen**, then open SweetBot from there before importing anything. [Apple’s Safari instructions](https://support.apple.com/en-us/guide/iphone/iph42ab2f3a7/ios)

Keep the Mac awake and SweetBot running. The private URL accepts signed-in users permitted by your Tailscale network. Add `--phone-user 'you@example.com'` if you want SweetBot to allow a single Tailscale login. Sign in with the same SweetBot account on each device to access the same data. [WebKit storage behavior](https://webkit.org/blog/14787/webkit-features-in-safari-17-2/#web-apps)

## Meal history

Open **Meals** and select **Add meal**. Enter a meal name and when you ate, then optionally attach a photo, add ingredients and portions, or enter nutrition totals. When a JPEG has an embedded capture time, SweetBot uses it to fill the time on a new meal unless you already edited that field.

SweetBot stores your meal entries in MySQL and keeps the photo files in private server storage. Use **View glucose** on a meal to see the imported glucose chart from 30 minutes before until two hours after you ate. Meals in a selected date range also appear on the imported glucose timeline.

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
- Glucose summary estimates use the Daily Review chart readings stored for the selected report.
- Daily Review supplies estimated chart readings and plotted pump events. Times and glucose values are reconstructed from the chart; missing intervals stay blank. Ambiguous, overlapping event labels are skipped.
- Reports lists the source sections and retains the original PDF. Logbook, Meal Summary and Sensor & Meter Overview are visible in the original report.
- The app reads date and time as printed in the report. Automatic CareLink sync and raw CSV import are future work.

Press Ctrl+C in the terminal to stop the local server.

## MySQL database setup

The initial migration creates the tables for accounts, profiles, reports, glucose readings, pump events, meals, photos, and chat. The server uses MySQL for structured data. Files use the private directory `.data/files` by default. Set `SWEETBOT_FILE_DIRECTORY` to an absolute path on your persistent storage. Back up both MySQL and that directory.

Install the database tools in the same Python environment you use for SweetBot. Create an empty MySQL 8.4 database and set `MYSQL_DATABASE`, `MYSQL_USER`, and `MYSQL_PASSWORD` in the shell. The default host and port are `127.0.0.1:3306`. Set `MYSQL_HOST` and `MYSQL_PORT` to override them. For a remote database, set `MYSQL_SSL_CA` to its trusted CA certificate file so the connector verifies the server identity.

```sh
python -m pip install -r requirements-db.txt
python -m database
```

The migration command records each completed SQL file and can be run again. Add changes as new numbered files under `migrations/`. Make each pending file safe to retry after a partial application because MySQL commits DDL statements individually.

Run the unit tests with `python -m unittest discover -s tests -v`. To run the MySQL integration tests too, point the same connection variables at a disposable database and run `SWEETBOT_TEST_MYSQL=1 python -m unittest discover -s tests -v`.

Open SweetBot and select **Create an account**. Choose a username and password and confirm your time zone. A new account starts with an empty library. For terminal setup, run `python -m persistence your-account --timezone Asia/Jerusalem`.

## Build and publish a container

From the SweetBot folder, build an ARM64 image for an Oracle Ampere VM. On the Mac with Podman, use `/opt/podman/bin/podman` in place of `docker`.

```sh
docker build --platform linux/arm64 -t ghcr.io/yotamye/sweetbot:0.1.0 .
docker login ghcr.io -u Yotamye
docker push ghcr.io/yotamye/sweetbot:0.1.0
```

At the registry password prompt, enter a GitHub personal access token **(classic)** with `write:packages`. For later releases, use a new version tag. To pull a private image on the VM, log in there with a token that has `read:packages`.

Create a private `.env.deploy` on the VM with `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, and `MYSQL_PASSWORD`. Use a MySQL address reachable from the container. For a remote database with TLS, mount the database CA certificate read-only and set `MYSQL_SSL_CA` to its path inside the container. Set `OPENAI_API_KEY` if you want meal analysis and chat. The image build context excludes credentials, PDFs, photos, and database files.

```sh
docker pull ghcr.io/yotamye/sweetbot:0.1.0
docker run -d --name sweetbot --restart unless-stopped \
  --env-file .env.deploy \
  -p 127.0.0.1:8765:8765 \
  -v sweetbot-files:/var/lib/sweetbot \
  ghcr.io/yotamye/sweetbot:0.1.0
docker logs -f sweetbot
```

The container applies the MySQL migrations on startup. The volume keeps uploaded files and server logs across container replacements. Moving the live app to a new host requires a separate MySQL export and a backup of the uploaded files. To use the app from an iPhone, configure Tailscale Serve on the VM and append `--phone-url` followed by that VM's Serve URL after the image name in the run command.
