# Airbnb Property Scraper — User Guide

This tool lets you paste any Airbnb property link and automatically collect all its details (title, price, amenities, reviews, host info, images, and more) into a clean JSON file — no coding required.

---

## What You Need

Make sure the following are installed before you begin:

- **Python 3** — [https://www.python.org/downloads](https://www.python.org/downloads) (download the latest version)
- **Google Chrome** — must be installed at its default location

---

## First-Time Setup (Do This Once)

### On Mac

Open **Terminal** (press `Cmd + Space`, type "Terminal", press Enter) and run these commands one by one:

**1. Go to the project folder:**
```
cd ~/Downloads/myproj/airbnb
```

**2. Create a virtual environment:**
```
python3 -m venv venv
```

**3. Activate the virtual environment:**
```
source venv/bin/activate
```

**4. Install dependencies:**
```
pip install -r requirements.txt
```

**5. Install Playwright's browser driver:**
```
playwright install chrome
```

---

### On Windows

Open **Command Prompt** (press `Windows + R`, type `cmd`, press Enter) and run these commands one by one:

**1. Go to the project folder:**
```
cd %USERPROFILE%\Downloads\myproj\airbnb
```

**2. Create a virtual environment:**
```
python -m venv venv
```

**3. Activate the virtual environment:**
```
venv\Scripts\activate
```

**4. Install dependencies:**
```
pip install -r requirements.txt
```

**5. Install Playwright's browser driver:**
```
playwright install chrome
```

---

## How to Run the Scraper

### On Mac

Open Terminal and run:
```
cd ~/Downloads/myproj/airbnb
source venv/bin/activate
python3 scraper.py
```

### On Windows

Open Command Prompt and run:
```
cd %USERPROFILE%\Downloads\myproj\airbnb
venv\Scripts\activate
python scraper.py
```

---

## Open the App in Your Browser

After running the command, the app will **automatically open in your default web browser** at:

```
http://localhost:5000
```

If the browser doesn't open automatically, open it yourself and go to that address.

The app looks like this:

```
┌─────────────────────────────────────────────────┐
│  🏠  Airbnb Property Scraper                     │
├─────────────────────────────────────────────────┤
│  Airbnb Property URL                            │
│  [https://www.airbnb.com/rooms/...____] [Scrape]│
│                                                 │
│  [ JSON ]  [ Formatted ]        [↓ Save JSON]  │
│                                                 │
│  Results appear here after scraping…           │
└─────────────────────────────────────────────────┘
```

> **Keep the Terminal / Command Prompt window open** while using the app — closing it will stop the server.

---

## How to Use the App

**Step 1 — Copy an Airbnb listing URL**

Go to any Airbnb property page in your browser and copy the full URL from the address bar. Example:
```
https://www.airbnb.com/rooms/12345678
```

**Step 2 — Paste the URL into the app**

Click inside the URL field and paste the link.
- Mac: `Cmd + V`
- Windows: `Ctrl + V`

**Step 3 — Click "Scrape"**

- A **Chrome browser window** will open automatically — this is normal. The tool is using it to visit the page and collect data. Do not close it.
- A loading spinner will appear while the scrape runs. Status messages will update as it progresses.
- Wait until the spinner disappears and the results appear.

> The whole process takes about **60–90 seconds** per listing.

**Step 4 — Switch between views**

Use the **JSON / Formatted** toggle at the top of the results panel:
- **JSON** — raw structured data you can copy or save
- **Formatted** — a clean, human-readable view with sections, images, reviews, and ratings

**Step 5 — Save the results**

Click **"↓ Save JSON"** and the file will download automatically. It will be named with the current date and time (e.g., `airbnb_20260521_143022.json`).

---

## What Data Is Collected

| Field | Description |
|---|---|
| Title | Listing name |
| Description | Full property description |
| Property type | e.g. "Entire serviced apartment" |
| Location | Address, city, coordinates |
| Capacity | Guests, bedrooms, beds, bathrooms |
| Sleeping arrangements | Bed types per room |
| Host | Name, rating, superhost status, bio |
| Highlights | Key features shown on the listing |
| Amenities | All amenities grouped by category |
| Reviews | All guest reviews with rating, date, and text |
| Ratings | Overall score + breakdown by category |
| Pricing | Price per night, original price |
| Policies | Check-in/out times, cancellation policy |
| Images | Direct links to all listing photos |

---

## Troubleshooting

**The browser tab doesn't open automatically**
Open your browser manually and go to `http://localhost:5000`.

**Chrome opens but the page shows a CAPTCHA or error**
Airbnb occasionally shows a verification page. Close the browser, wait a few minutes, and try again.

**"No module named flask" or "No module named playwright" error**
You forgot to activate the virtual environment. Run `source venv/bin/activate` (Mac) or `venv\Scripts\activate` (Windows) first, then try again.

**"python3 is not recognized" error on Windows**
Try using `python` instead of `python3` in all commands.

**The scrape finishes but amenities or reviews are missing**
Airbnb may have updated their website. The tool will still collect all other data.

**Closing the Terminal / Command Prompt window**
This stops the server. Re-run `python3 scraper.py` (or `python scraper.py` on Windows) to restart it.
