# KRHH Roster Telegram Bot — Railway Deployment

Polls your Google Sheet every 60 seconds. Notifies you of duty changes 24/7.

---

## Before anything — revoke your exposed token
@BotFather → /mybots → your bot → API Token → Revoke → copy new token.

---

## Step 1 — Make sheet public
Google Sheets → File → Share → Anyone with the link → Viewer → Done.

---

## Step 2 — Push to GitHub
1. Go to github.com → sign in → New repository → name it roster-bot → Create
2. Upload these files: bot.py, requirements.txt, railway.toml
   (drag and drop them into the repo page)

---

## Step 3 — Deploy on Railway
1. Go to railway.app → sign up / log in with GitHub (free)
2. New Project → Deploy from GitHub repo → select roster-bot
3. Railway auto-detects Python and deploys

---

## Step 4 — Set environment variables
In Railway dashboard → your project → Variables tab → add these 4:

| Key           | Value                                          |
|---------------|------------------------------------------------|
| BOT_TOKEN     | your new token from BotFather                  |
| YOUR_NAME     | THIRU                                          |
| SHEET_ID      | 1bhyYNGWzHhNdtFYPWZlDOWWjvK8Haa2nq9iMCpv4b1E |
| POLL_INTERVAL | 60                                             |

After adding variables, Railway auto-redeploys.

---

## Step 5 — Activate bot
Open your Telegram bot → tap Start → buttons appear → you're live.

---

## Cost
Railway Hobby plan = $5/month. No credit card for trial ($5 free credit for first month).
After trial: add card, $5/month flat.

---

## Bot buttons

| Button         | What it does                        |
|----------------|-------------------------------------|
| 📋 My Duties   | Your full schedule this month       |
| 🔍 Search Name | Type any name to see their schedule |
| 📖 Duty Codes  | All acronyms explained              |
| 🎨 Colour Legend | Colour codes meaning              |

---

## Duty codes

| Code | Meaning             |
|------|---------------------|
| OFF  | Off day             |
| OIL  | Off in lieu         |
| AL   | Annual leave        |
| MA   | Medical appointment |
| B    | Blocked             |
| S    | Screening           |
| HL   | Half day leave      |
| MC   | Medical cert / sick |

## Shift types

| Format     | Meaning   |
|------------|-----------|
| ~text~     | AM shift  |
| _text_     | PM shift  |
| plain text | Full day  |

## Colour codes

| Colour  | Meaning   |
|---------|-----------|
| Orange  | DB/Mandai |
| Magenta | Stagmont  |
| Cyan    | Reserve   |
| Yellow  | External  |
| Red     | Sign      |
| Green   | IC        |
