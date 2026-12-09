# SweetBot

SweetBot is a local glucose dashboard for CareLink Personal PDF exports. It runs on your computer and saves imported reports and their extracted data in this browser’s storage. Open the same address in the same browser profile to see your imports again.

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

Open [SweetBot](http://127.0.0.1:8765) and choose **Import PDF**. The app starts with illustrative data. The server listens only on your computer and processes PDF uploads in memory.

Use **Language** in the sidebar to switch between English and Hebrew. SweetBot remembers the choice in this browser and uses it for new meal photo estimates. Your saved entries and original PDFs keep their original text.

## Open SweetBot on an iPhone

Use Tailscale Serve to give the Mac-hosted app a private HTTPS address. Install and sign in to Tailscale on the [Mac](https://tailscale.com/docs/install/mac) and [iPhone](https://tailscale.com/docs/install/ios). The iPhone's account must have access to the Mac under your Tailscale network's rules.

1. On the Mac, run `tailscale serve --bg 8765` and follow the HTTPS setup prompt if it appears. Copy the HTTPS address it prints. If the command is unavailable with the Mac App Store version, run `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg 8765`. [Tailscale CLI on Mac](https://tailscale.com/docs/reference/tailscale-cli?tab=macos)
2. Stop the previous SweetBot instance, then run the command below from the SweetBot folder. Replace the example address with your Serve URL.

   ```sh
   ./start.command --phone-url 'https://your-mac.your-tailnet.ts.net'
   ```

3. Open the Serve URL in Safari on the iPhone. If you want to use it from the Home Screen, use **Share → Add to Home Screen**, then open SweetBot from there before importing anything. [Apple’s Safari instructions](https://support.apple.com/en-us/guide/iphone/iph42ab2f3a7/ios)

Keep the Mac awake and SweetBot running. The private URL accepts signed-in users permitted by your Tailscale network. Add `--phone-user 'you@example.com'` if you want SweetBot to allow a single Tailscale login. The Mac, iPhone Safari, and an iPhone Home Screen web app each keep their own reports, photos, meals, and profile. Import a CareLink PDF from Files on the phone to start its history. [WebKit storage behavior](https://webkit.org/blog/14787/webkit-features-in-safari-17-2/#web-apps)

## Meal history

Open **Meals** and select **Add meal**. Enter a meal name and when you ate, then optionally attach a photo, add ingredients and portions, or enter nutrition totals. When a JPEG has an embedded capture time, SweetBot uses it to fill the time on a new meal unless you already edited that field.

The browser stores your meal entries and photos locally. Use **View glucose** on a meal to see the imported glucose chart from 30 minutes before until two hours after you ate. Meals in a selected date range also appear on the imported glucose timeline.

## Meal agent and profile

Use **Profile** to save age, height, weight, the insulin-to-carb ratio recorded in your care plan, your pump and sensor models, and care notes. The browser keeps these details locally. SweetBot uses the profile as a reference.

**Meal agent** uses an optional OpenAI connection to estimate nutrition from up to five photos of the same meal. Put your key in the `.env` file in the SweetBot folder:

```dotenv
OPENAI_API_KEY=
```

Paste the key after `=` and save. SweetBot reloads automatically if it was started with `./start.command`. An API key already set in the server's environment takes precedence.

Photo estimates default to GPT-6 Luna with reasoning effort set to `none`. An `OPENAI_MODEL` value in the server's environment overrides the default model.

When you select **Estimate nutrition**, SweetBot sends resized JPEG copies without embedded metadata. Review the suggested foods, portions, and nutrition, then choose **Continue to meal log** to edit and save the meal with the first photo. Use your pump’s bolus tool and diabetes care plan for dose and timing decisions.

Open **Chat** to ask questions about food or send a meal photo. The conversation stays open while you switch views and clears when you reload. **Save photo to Meals** opens an editable meal entry with the photo and any available nutrition estimate. Select **Save meal** to add it to your browser’s meal history. You can also save a photo directly from the attachment preview before sending it.

## Supported data

- The importer was developed against an English MiniMed 780G / Simplera export in US Letter landscape format.
- Assessment and Progress summary cards show the printed values and their original date range. Changing the timeline zoom preserves that source period.
- Weekly Review and Daily Review supply estimated chart readings and plotted pump events. Times and glucose values are reconstructed from the chart; missing intervals stay blank. Ambiguous, overlapping event labels are skipped.
- Reports lists the source sections and retains the original PDF. Logbook, Meal Summary and Sensor & Meter Overview are visible in the original report.
- The app reads date and time as printed in the report. Automatic CareLink sync and raw CSV import are future work.

Press Ctrl+C in the terminal to stop the local server.
