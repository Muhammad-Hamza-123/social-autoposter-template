# Social Autoposter Template (Instagram Reels + Facebook Page)

Automated daily **Instagram Reels & Photos** + **Facebook Page** publishing powered by **GitHub Actions**, **AIINST** (`aiinst.dev`), **Pollinations** (`zimage`), and **[AutopilotHQ](https://autopilothq.vercel.app)** — with **zero Vercel video bandwidth** and **zero Meta Business Verification**.

---

## Architecture Overview
- **Zero-Cost Cloud Scheduling:** Triggered accurately every 15 minutes at your chosen PKT posting time (default **7:00 PM PKT** Instagram / **7:05 PM PKT** Facebook Page, editable anytime inside **AutopilotHQ**) — even when your laptop is turned off.
- **Zero Vercel Bandwidth for Videos:** Your laptop uploads `.mp4` Reels directly to your private repo's **`reels-media` GitHub Release**, and the PWA streams directly via GitHub CDN redirect.
- **Large Video Safe (`> 240 MB` / `> 500 MB`):** Videos larger than 240 MB are automatically compressed to clean 1080p H.264 (`< 300 MB` Meta Reels limit) via FFmpeg before Meta ingestion while keeping your original file untouched locally.
- **Smart Daily Sync:** If no Facebook post was created manually for the day, **Auto-Generate Daily** drafts one from today's Reel `.srt` transcript (or video title) for your mobile review.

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
7. **Connect Business Instagram & Accept Instagram Tester Invite (Mandatory in Development Mode!):**
   - **Step A (Switch to Business Account in Instagram App):** Open the Instagram mobile app -> **Settings -> Account type and tools -> Switch to professional account -> Business** (do not leave it as Personal!), then link it to your Facebook Page (*Facebook Page Settings -> Linked Accounts -> Instagram*).
   - **Step B (Add Instagram Tester):** In Meta Developers left sidebar open **App Roles -> Roles**. Confirm your Facebook account is **Administrator**. Next to **Instagram Testers**, click **Add People**, enter your Instagram username, and submit.
   - **Step C (Accept the Pending Tester Invite):** Right next to your newly added Instagram account it will say **Pending** with a link. Click that link (or open Instagram Web/App -> **Settings -> Website Permissions / Apps and Websites -> Tester Invites**) and click **Accept**! *Meta Graph API will NOT detect your Instagram account until this invite is Accepted!*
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
2. **Sign Up in [AutopilotHQ PWA](https://autopilothq.vercel.app)**:
   - Open **[https://autopilothq.vercel.app](https://autopilothq.vercel.app)** -> tap **Create Account** -> enter your Name + a **strong unique 6–12 digit PIN** (no sequential/repeated PINs like `123456` or `111111`) -> choose **Instagram & Facebook Autoposter** -> wait for Admin approval.
3. **Open `⚙ Repo Setup` (top bar / sidebar of AutopilotHQ) — Exact Fields to Fill**:
   - **`Your Private GitHub Repository`**: paste `yourusername/your-cloned-repo`
   - **`GitHub Personal Access Token`**: paste your `ghp_...` token *(stored safely in backend + used to push encrypted Actions Secrets into `Repo Settings -> Secrets -> Actions` automatically)*
   - **`Meta Long-Lived Access Token`**: paste your 60-day **`EAA...`** token from Step 2.8
   - **What about `IG_PAGE_ID` and `IG_USER_ID`?** **Do NOT look for or paste IDs manually!** Click **Verify & Auto-Configure Repo** and the PWA calls Meta `me/accounts`, detects both IDs, and encrypts everything into your GitHub Repo automatically.
   - *(Optional)* Expand **Optional: AI & Image Keys** to enter your AIINST Instance IDs/API Key (`aiinst.dev`) and Pollinations API Key (`pollinations.ai`).

---

## Step 4 (Optional): Connect Your Laptop Reels Folder (`setup_local_watcher.bat`)
1. Install [Python 3.10+](https://python.org) and [GitHub CLI (`gh`)](https://cli.github.com), then run `gh auth login`.
2. Double-click **`setup_local_watcher.bat`** inside this cloned folder:
   - A native **Windows Folder Picker** opens — select the folder where your video editor / Reel engine saves `.mp4` + `.srt` files.
   - It writes `WATCH_EXPORT_DIR` into `.env` and registers a silent background watcher (`SocialAutoposterWatcher`) with zero terminal popups.

---

## Step 5: Automatic Captions, `#Hashtags` & Optional Upgrades
Whenever your laptop watcher picks up a newly uploaded `.mp4` video (from `WATCH_EXPORT_DIR`):
1. **With `.srt` transcript:** The spoken subtitles are sent to your **AIINST** copywriter agent (if configured) to write a scroll-stopping hook, concise summary, CTA, and 6–8 targeted `#hashtags`.
2. **Without `.srt` transcript:** Automation still runs 100% normally — captions & `#hashtags` are generated cleanly from the `.mp4` filename/title and your brand details (via AIINST if connected, or a ready-to-post fallback template).
3. **Full Edit Control in PWA:** Inside the **Instagram** and **Facebook** tabs of **[AutopilotHQ](https://autopilothq.vercel.app)**, you can edit any caption, add/remove `#hashtag` pills, or tap **Regenerate AI** before approving.

### Optional Add-Ons (Enable Whenever Needed)
- **AIINST (`aiinst.dev` — Smart AI Copy & FB Post Writer):** Sign into **aiinst.dev** -> create **2 Instances**:
  - **Instance 1 (`AIINST_INSTANCE_ID` — Instagram Caption Agent):**
    > *"You are a viral social media copywriter. Never copy or paraphrase spoken SRT voiceover lines — viewers already hear the audio. Treat the SRT strictly as hidden context and write a fresh companion caption: (1) a brand-new curiosity/contrarian hook on line 1, (2) 2-3 save-worthy builder insights in fresh words, (3) an original comment CTA, and (4) 6-8 targeted hashtags. Output ONLY the final caption."*
  - **Instance 2 (`AIINST_FB_INSTANCE_ID` — Facebook Post Generator):**
    > *"You are a content strategist. Output STRICT JSON `{category, headline, subheadline, bullets, image_prompt, caption}` for an educational social post card."*
  - Paste your Server API Key (`sk_live_...`) + both `inst_...` IDs in **AutopilotHQ -> `⚙ Repo Setup` -> Optional: AI & Image Keys**.
- **Pollinations API Key (`pollinations.ai` — Custom AI Visuals for FB Cards):** Optional key if you want custom AI-generated backgrounds on daily Facebook cards (otherwise clean branded educational Pillow cards or your own **Upload Image** photos work without any key).
- **Custom Posting Time & Away Dates:** Change your daily posting time (`HH:MM PKT`) independently for Instagram and Facebook right inside each tab (`⏰ Schedule · Away`), set unattended **Away Dates**, or toggle **Cross-Post to FB** on any Reel.
- **500 MB+ / Large Video Auto-Optimization:** If FFmpeg is installed on your system (and automatically on GitHub Actions), any `.mp4` over 240 MB is cleanly compressed under Meta's 300 MB Reels cap before publishing.

---

## Rolling Buffer & Offline Laptop Behavior (15 or 30/Day, Max 100 Stack)
Once setup is complete, you only ever **drop videos into your chosen folder**:
- **Rolling Daily Buffer (Default — Configurable inside PWA):**
  - **Videos Folder (`Export/videos/` or `Export/*.mp4`):** Up to **15 (or 30) videos/day** (max **100** stacked active videos), strictly FIFO.
  - **Photos Folder (`Export/photos/` or Upload inside PWA):** Up to **50 photos/day** (max **200** stacked active photos), strictly FIFO.
  - **Flexible Daily Mix (`Videos/Day + Photos/Day`):** Combine e.g. `1 video + 3 photos/day` or `2 photos/day`, filter by weekday (`Mon`..`Sun`) & exact time, or multi-select any items to schedule sequentially on a chosen date inside **[AutopilotHQ](https://autopilothq.vercel.app)**.
- **What if the laptop shuts off mid-day (e.g. after pushing only 7 out of 15)?**
  - Every committed video is tracked directly in `ig_queue_state.json`. If you turn your laptop back on **the same day**, it sees 7 uploaded today and pushes only the remaining **8 (`#8..#15`)** to complete Monday's 15. If it stays off until **Tuesday**, it starts cleanly at **`#8`** and pushes up to 15 (`#8..#22`) — **zero videos skipped, zero duplicates**.
- **Laptop Turned OFF for 2–3 Days?** All buffered videos synced while your laptop was on remain stored on GitHub Release `reels-media` and visible in the PWA. GitHub Actions continues publishing **1 Reel/day (7:00 PM PKT)** even while your laptop is completely OFF! When the stacked queue drops below 100, turning the laptop back on picks the next batch automatically.
- **Tap `✓ Approve All (N)` in PWA:** Marks every queued pending video as `approved` in order so they post 1 per day automatically.
- **Want Strictly `Pick 1/Day` + `Auto-Approve`?** Turn on **`Pick 1/Day Mode: ON`** + **`Auto-Approve Picked: ON`** inside the PWA Instagram tab to pick, AI-caption, auto-approve, and post strictly **1 video per day**.
