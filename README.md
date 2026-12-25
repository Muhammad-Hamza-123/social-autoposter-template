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

## Step 3: Create Your PWA Account & Auto-Configure Secrets (`⚙ Repo Setup`)
1. Open the **Jarvis Social PWA** on your phone or browser.
2. Tap **Create Account**, enter your **Name**, pick a **4–12 digit PIN**, select **Instagram & Facebook Autoposter**, and submit (**Pending Admin Approval**).
3. Once Admin approves your account, sign in with your PIN:
   - You will see **2 bottom tabs (`Instagram`, `Facebook`)** and **`⚙ Repo Setup`** at the top.
4. Open **`⚙ Repo Setup`** and enter:
   - Your private **GitHub Repo** (`username/repo`) + **GitHub Token** (`repo` & `workflow` permissions)
   - Your **Meta 60-Day Access Token** (`EAA...`)
   - Your **AIINST** API Key & Instance ID(s) (`aiinst.dev`)
   - Optional **Pollinations** API Key (`gen.pollinations.ai`) + your **Brand Name & Handle**
5. Click **Verify & Auto-Configure Repo** — the PWA automatically discovers your **Facebook Page ID** & **Instagram Business ID** and encrypts/uploads all secrets straight into your GitHub Repo!

---

## Step 4 (Optional): Connect Your Laptop Reels Folder (`setup_local_watcher.bat`)
If you export `.mp4` Reels (+ `.srt` transcripts) on your laptop and want them to appear automatically in the PWA **Instagram** tab:
1. Install [Python 3.10+](https://python.org) and [GitHub CLI (`gh`)](https://cli.github.com), then run `gh auth login`.
2. Double-click **`setup_local_watcher.bat`** inside this cloned folder:
   - A native **Windows Folder Picker** opens — select the folder where your video editor / Reel engine saves finished `.mp4` + `.srt` files (or press Cancel to use this repo's `Export/` folder).
   - It saves `WATCH_EXPORT_DIR` into `.env` and registers a silent background watcher (`SocialAutoposterWatcher`) with zero terminal popups.
3. Every time a new `.mp4` lands in that folder, it uploads straight to your GitHub Release `reels-media` and triggers a review card in the PWA!
