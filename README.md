# Pulse

An Instagram-style feed of the latest stories from 50 free sources across five topics: AI, Product, Tech, Geopolitics and Sports. It runs in the browser with no AI calls, no accounts and no build step. Every post links to the original article.

## Files

| File | What it does |
|---|---|
| `index.html` | The whole app. The source list lives in its `<script id="sources">` block. |
| `scrape.py` | Snapshot scraper (Python standard library only). Reads the source list from `index.html` and writes `feed.json`. |
| `feed.json` | The latest snapshot. Loads instantly; the live scrape is then merged on top. |
| `worker.js` | Optional Cloudflare Worker proxy that lets every source scrape live. |
| `manifest.webmanifest`, `sw.js`, `icons/` | Make it an installable app (PWA) that opens instantly and works offline from the last snapshot. |
| `.github/workflows/scrape.yml` | Runs `scrape.py` every 30 minutes and commits `feed.json`. |

## Install it on your phone

- **iPhone (Safari):** open the site, tap **Share**, then **Add to Home Screen**.
- **Android (Chrome):** tap **Install** in the top bar, or use ⋮ → **Install app**.

It then opens full screen from its own icon. Long-press the icon for shortcuts to AI, Sports and Saved.

## What makes the feed rank the way it does

- **Fresh first:** the last 48 hours, then the rest of the week. Anything older sits below a "You're all caught up" divider.
- **For you** rotates through the five topics, so weekly AI and product reads aren't buried under breaking news.
- **Trending:** when 2 or more outlets cover the same story, the posts merge into one, with a 🔥 badge and "Also on" links to every version. The biggest stories appear in the **Top stories** row.
- **Social proof:** Hacker News points and Hugging Face upvotes are shown like a like count.
- **Images:** when a feed has no picture, the scraper takes the article's own preview image (`og:image`). It also upgrades tiny thumbnails and drops logos and tracking pixels.

## How the scraping works

Every time you refresh, the page:

1. Loads `feed.json`, so you see stories immediately.
2. Scrapes all 50 sources live from your browser. For each source it tries your own proxy if you set one, then a direct fetch (about 10 feeds allow this), then [rss2json](https://rss2json.com), then a raw proxy. Relays that start refusing are skipped for the rest of that refresh, and a refresh never waits more than 25 seconds.
3. Shows a "New posts" pill if new stories arrive while you're scrolling.

Without your own proxy, only some sources come live on each refresh. That's because rss2json's free tier rate-limits bursts, so the rest come from the snapshot (at most 30 minutes old).

## Optional: live scraping of every source (free, about 2 minutes)

1. Sign up at dash.cloudflare.com (the free plan allows 100k requests a day).
2. Go to **Workers & Pages → Create → Worker**, give it a name such as `pulse-proxy`, and click **Deploy**.
3. Click **Edit code**, paste in the contents of `worker.js`, and click **Deploy**.
4. In `index.html`, set `const PROXY = "https://pulse-proxy.<your-subdomain>.workers.dev/?url=";`, then commit and push.

Every refresh then scrapes all 50 feeds live, with 8 running at once and each one cached at the edge for 5 minutes. The worker only proxies the feed hosts listed in it, so nobody else can use it as an open proxy.

## Put it on GitHub Pages

```bash
cd ~/Desktop/pulse_feed
git init && git add . && git commit -m "Pulse feed"
git branch -M main
git remote add origin https://github.com/<you>/pulse.git
git push -u origin main
```

Then, in the repository on GitHub:

- **Settings → Pages:** set the source to *Deploy from a branch*, branch `main`, folder `/ (root)`.
- **Settings → Actions → General → Workflow permissions:** choose *Read and write*, so the Action can commit `feed.json`.
- **Actions tab:** run "Refresh feed snapshot" once by hand.

## Add or remove a source

Edit the JSON block in `index.html`: `{"id", "name", "topic": ai|pm|tech|geo|sports, "site", "url"}`. Run `python3 scrape.py` locally to check that it parses.

## Notes

- Likes and saves use `sessionStorage`. They survive a page reload but clear when you close the tab.
- Lenny's Newsletter and Product Growth are partly paywalled, so paid posts show only a preview, and the article link opens their page.
