# SweetBot

SweetBot is a local glucose dashboard for CareLink Personal PDF exports. It runs on your computer and saves imported reports and their extracted data in this browser’s storage. Open the same address in the same browser profile to see your imports again.

## Run locally

On this Mac, run `./start.command` from the SweetBot folder. The launcher can use the Python runtime bundled with Codex.

If that runtime is unavailable, install Python and set up the project environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./start.command
```

Open [SweetBot](http://127.0.0.1:8765) and choose **Import PDF**. The app starts with illustrative data. The server listens only on your computer and processes PDF uploads in memory.

Use **Language** in the sidebar to switch between English and Hebrew. SweetBot remembers the choice in this browser and uses it for new meal photo estimates. Your saved entries and original PDFs keep their original text.

## Meal history

Open **Meals** and select **Add meal**. Enter a meal name and when you ate, then optionally attach a photo, add ingredients and portions, or enter nutrition totals. When a JPEG has an embedded capture time, SweetBot uses it to fill the time on a new meal unless you already edited that field.

The browser stores your meal entries and photos locally. Use **View glucose** on a meal to see the imported glucose chart from 30 minutes before until two hours after you ate. Meals in a selected date range also appear on the imported glucose timeline.

## Meal agent and profile

Use **Profile** to save age, height, weight, the insulin-to-carb ratio recorded in your care plan, your pump and sensor models, and care notes. The browser keeps these details locally. SweetBot uses the profile as a reference.

**Meal agent** includes Type 1 diabetes resources and an optional OpenAI connection for photo-based meal estimates. Put your key in the `.env` file in the SweetBot folder:

```dotenv
OPENAI_API_KEY=
```

Paste the key after `=`, save, and restart SweetBot with `./start.command`. An API key already set in the server's environment takes precedence.

Photo estimates default to GPT-6 Luna with reasoning effort set to `none`. An `OPENAI_MODEL` value in the server's environment overrides the default model.

When you select **Estimate nutrition**, SweetBot sends a resized JPEG without embedded metadata. Review the suggested foods, portions, and nutrition, then choose **Continue to meal log** to edit and save the meal. Use your pump’s bolus tool and diabetes care plan for dose and timing decisions.

## Supported data

- The importer was developed against an English MiniMed 780G / Simplera export in US Letter landscape format.
- Assessment and Progress summary cards show the printed values and their original date range. Changing the timeline zoom preserves that source period.
- Weekly Review and Daily Review supply estimated chart readings and plotted pump events. Times and glucose values are reconstructed from the chart; missing intervals stay blank. Ambiguous, overlapping event labels are skipped.
- Reports lists the source sections and retains the original PDF. Logbook, Meal Summary and Sensor & Meter Overview are visible in the original report.
- The app reads date and time as printed in the report. Automatic CareLink sync, raw CSV import, and free-form agent chat are future work.

Press Ctrl+C in the terminal to stop the local server.
