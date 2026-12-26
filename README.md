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

## Step 2: Meta Developer Setup (Exact UI Click-Path — Zero Business Verification!)
> Keep your App in **Development Mode** and NEVER attach a Business Portfolio so Meta never asks for business verification documents.

1. Open [developers.facebook.com](https://developers.facebook.com) -> click **My Apps** -> **Create App** (top-right corner).
2. **App details**: Enter App Name (e.g., `MySocialAutoposter`) & Contact Email -> click **Next**.
3. **Use cases**:
   - Select **Manage everything on your Page** AND **Manage messaging and content on Instagram** (under Content Management / Instagram API) -> click **Next**.
4. **Business**: Select **"I don't want to connect a business portfolio yet"** -> click **Next**.
5. **Requirements**: Click **Next** -> **Overview**: click **Create App**.
6. **Customize Use Cases & Add Permissions (on App Dashboard)**:
   - Open your App **Dashboard** -> click **Customize** on your Page / Instagram use case -> open **Permissions and Features** and add (`Ready for testing`):
     - `pages_show_list`
     - `pages_read_engagement`
     - `pages_manage_posts` *(for Facebook Page auto-posting)*
     - `business_management`
     - `instagram_basic`
     - `instagram_content_publish`
     - *(optional)* `instagram_manage_contents`
7. **Connect Instagram & App Roles**:
   - Ensure your Instagram account is a **Professional (Creator or Business)** account linked to your Facebook Page (`Facebook Page Settings -> Linked Accounts -> Instagram`).
   - In the Meta App sidebar open **App Roles -> Roles**: verify your Facebook account is **Administrator**. If you connect an extra Instagram account under Development Mode, click **Add People -> Instagram Tester** and accept the invite inside Instagram (*Settings -> Apps and Websites -> Tester Invites*).
8. **Generate & Extend Your 60-Day Token (`Tools -> Graph API Explorer`)**:
   - In the top bar click **Tools -> Graph API Explorer**.
   - Right panel -> select your **Meta App** -> keep **User Token**.
   - Under **Permissions**, add all 6 permissions listed above (`pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `business_management`, `instagram_basic`, `instagram_content_publish`).
   - Click **Generate Access Token**. In the Facebook login popup, click **Edit Access** and **explicitly check your Facebook Page AND your Instagram account** (skipping this causes `me/accounts` to return empty!).
   - Click the blue **`(i)`** icon next to the generated token -> **Open in Access Token Tool** -> click **Extend Access Token** -> copy that long **60-Day Token** (`EAA...`).

---

## Step 3: Where to Put Your GitHub Token, Repo & Meta Token (`⚙ Repo Setup`)
1. **Create a GitHub Personal Access Token**:
   - Go to [github.com/settings/tokens/new](https://github.com/settings/tokens/new) (**Tokens (classic)**), check **`repo`** and **`workflow`**, click **Generate token**, and copy `ghp_...`.
2. **Sign Up in Jarvis Social PWA**:
   - Open the PWA -> tap **Create Account** -> enter Name + PIN -> choose **Instagram & Facebook Autoposter** -> wait for Admin approval.
3. **Open `⚙ Repo Setup` (top bar of PWA) — Exact Fields to Fill**:
   - **`Your Private GitHub Repository`**: paste `yourusername/your-cloned-repo`
   - **`GitHub Personal Access Token`**: paste your `ghp_...` token *(stored safely in backend + used to push encrypted Actions Secrets into `Repo Settings -> Secrets -> Actions` automatically)*
   - **`Meta Long-Lived Access Token`**: paste your 60-day **`EAA...`** token from Step 2.8
   - **What about `IG_PAGE_ID` and `IG_USER_ID`?** **Do NOT look for or paste IDs manually!** Click **Verify & Auto-Configure Repo** and the PWA calls Meta `me/accounts`, detects both IDs, and encrypts everything into your GitHub Repo automatically.
   - *(Optional)* Expand **AI & Image Keys** to enter your AIINST Instance IDs/API Key (`aiinst.dev`) and Pollinations API Key.

---

## Step 4 (Optional): Connect Your Laptop Reels Folder (`setup_local_watcher.bat`)
1. Install [Python 3.10+](https://python.org) and [GitHub CLI (`gh`)](https://cli.github.com), then run `gh auth login`.
2. Double-click **`setup_local_watcher.bat`** inside this cloned folder:
   - A native **Windows Folder Picker** opens — select the folder where your video editor / Reel engine saves `.mp4` + `.srt` files.
   - It writes `WATCH_EXPORT_DIR` into `.env` and registers a silent background watcher (`SocialAutoposterWatcher`) with zero terminal popups.

---

## Rolling Buffer & Offline Laptop Behavior (15/Day, Max 100 Stack)
Once setup is complete, you only ever **drop videos into your chosen folder**:
- **Rolling Daily Buffer (Default):** Whenever your laptop is ON, the watcher scans silently every 30s and syncs **up to 15 new `.mp4` videos per PKT day** (5 per upload batch, strictly **FIFO in the exact order added**) up to a **100-video max active stack** on GitHub Releases + PWA.
- **Laptop Turned OFF for 2–3 Days?** All buffered videos synced while your laptop was on remain stored on GitHub Release `reels-media` and visible in the PWA. GitHub Actions continues publishing **1 Reel/day (7:00 PM PKT)** even while your laptop is completely OFF! When the stacked queue drops below 100 and a new day starts, turning the laptop back on picks the next 15/day automatically.
- **Tap `✓ Approve All (N)` in PWA:** Marks every queued pending video as `approved` in order so they post 1 per day automatically.
- **Want Strictly `Pick 1/Day` + `Auto-Approve`?** Turn on **`Pick 1/Day Mode: ON`** + **`Auto-Approve Picked: ON`** inside the PWA Instagram tab to pick, AI-caption, auto-approve, and post strictly **1 video per day**.
