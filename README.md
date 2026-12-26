# Social Autoposter Template (Instagram Reels + Facebook Page)

Automated daily **Instagram Reels** + **Facebook Page** publishing powered by **GitHub Actions**, **AIINST** (`aiinst.dev`), **Pollinations** (`zimage`), and the **Jarvis Social PWA** — with **zero Vercel video bandwidth** and **zero Meta Business Verification**.

---

## Architecture Overview
- **Zero-Cost Cloud Scheduling:** GitHub Actions publishes daily at **7:00 PM PKT** (Instagram Reels) and **7:05 PM PKT** (Facebook Page Posts) — even when your laptop is turned off.
- **Zero Vercel Bandwidth for Videos:** Your laptop uploads `.mp4` Reels directly to your private repo's **`reels-media` GitHub Release**, and the PWA streams directly via GitHub CDN redirect.
- **Smart Daily Sync:** If no Facebook post was created manually for the day, **Auto-Generate Daily** drafts one from today's Reel `.srt` transcript for your mobile review (auto-approving at 7:05 PM PKT unless you click Reject).

---

## Step 1: Clone This Template Into Your Private GitHub Repo
1. Click **Use this template** -> **Create a new repository** on GitHub (or clone & push into a brand-new **Private** repo under your GitHub account):
   ```bash
   git clone https://github.com/Muhammad-Hamza-123/social-autoposter-template.git my-social-autoposter
   cd my-social-autoposter
   git remote set-url origin https://github.com/<YOUR_GITHUB_USERNAME>/<YOUR_PRIVATE_REPO>.git
   git push -u origin main
   ```
2. **Important:** Keep your cloned repo **Private** (GitHub Actions + Secrets run cleanly on private repos).

---

## Step 2: Meta Developer Setup (Development Mode — No Business Verification!)
> Keep your Meta App in **Development Mode** so you never have to submit business verification documents.

1. Go to [developers.facebook.com/apps](https://developers.facebook.com/apps) -> **Create App**.
2. Choose **Other** -> **Business** (or **Consumer/Business**), attach **No Business Manager** if personal, name your app.
3. Add **Use Cases**:
   - **Manage everything on your Page** (gives `pages_manage_posts`, `pages_show_list`, `pages_read_engagement`)
   - **Instagram API** / Graph permissions (`instagram_basic`, `instagram_content_publish`, `business_management`)
4. Make sure your **Instagram Professional (Creator/Business)** account is linked to your **Facebook Page** (`Page Settings -> Linked Accounts -> Instagram`).
5. Open **Tools -> Graph API Explorer**:
   - Select your App -> **User Token** -> check permissions:
     `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `business_management`, `instagram_basic`, `instagram_content_publish`.
   - Click **Generate Access Token** -> authorize your Page & Instagram account.
   - Click the `(i)` icon next to the token -> **Open in Access Token Tool** -> click **Extend Access Token** to get your **60-Day Token** (`EAA...`).

---

## Step 3: Create Your GitHub Token + Configure PWA (`⚙ Repo Setup`)
1. Generate a **GitHub Personal Access Token**:
   - Go to [github.com/settings/tokens/new](https://github.com/settings/tokens/new) (**Tokens (classic)**).
   - Check **`repo`** and **`workflow`**, click **Generate token**, and copy your `ghp_...` token.
2. Open the **Jarvis Social PWA** on your phone or browser:
   - Tap **Create Account**, enter your **Name**, pick a **4–12 digit PIN**, select **Instagram & Facebook Autoposter**, and submit (**Pending Admin Approval**).
3. Once Admin approves your account, sign in with your PIN:
   - You will see **2 bottom tabs (`Instagram`, `Facebook`)** and **`⚙ Repo Setup`** at the top.
4. Open **`⚙ Repo Setup`** and enter:
   - Your private **GitHub Repo** (`username/repo`) + your **`ghp_...` GitHub Token**
   - Your **Meta 60-Day Access Token** (`EAA...`) — *do NOT look for Page ID or IG User ID manually; the PWA discovers both automatically from this token!*
   - Optional: Your **AIINST** API Key & Instance ID(s) (`aiinst.dev`), **Pollinations** API Key, and **Brand Name & Handle**
5. Click **Verify & Auto-Configure Repo** — all secrets are automatically encrypted and saved straight into your GitHub Repo!

---

## Step 4 (Optional): Connect Your Laptop Reels Folder (`setup_local_watcher.bat`)
If you export `.mp4` Reels (+ `.srt` transcripts) on your laptop and want them to appear automatically in the PWA **Instagram** tab:
1. Install [Python 3.10+](https://python.org) and [GitHub CLI (`gh`)](https://cli.github.com), then run `gh auth login`.
2. Double-click **`setup_local_watcher.bat`** inside this cloned folder:
   - A native **Windows Folder Picker** opens — select the folder where your video editor / Reel engine saves finished `.mp4` + `.srt` files (or press Cancel to use this repo's `Export/` folder).
   - It saves `WATCH_EXPORT_DIR` into `.env` and registers a silent background watcher (`SocialAutoposterWatcher`) with zero terminal popups.

---

## Bulk Folder & Daily Automation (1,500+ Videos Supported!)
Once setup is complete, you only ever **drop videos into your chosen folder**:
- **Rolling Cloud Buffer (Default):** Even if you drop **1,500 `.mp4` videos** into your folder at once, the watcher safely buffers up to **15 unposted Reels** in the cloud at a time, generates AI captions, and automatically brings in the next videos as previous days finish publishing.
- **Tap `✓ Approve All (N)` in PWA:** Approves every queued video in order so **1 Reel publishes automatically every day at 7:00 PM PKT**.
- **Want 100% Hands-Free (`Pick 1/Day` + `Auto-Approve`)?** Toggle **`Pick 1/Day Mode: ON`** and **`Auto-Approve Picked: ON`** inside the PWA Instagram tab — your laptop picks strictly **1 video per day** from your bulk folder, auto-approves it, and GitHub Actions posts it at **7:00 PM PKT** every single day with zero manual clicks!
