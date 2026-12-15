# Syncing read marks and Read later across devices

Optional. Without it, each browser keeps its own read marks and Read later list. The copy-and-paste Sync code still works without any setup.

With it, the page saves both to a file (`state.json`) in a private repo of yours, the same way Shop Book saves edits. Nothing is stored in this repo, and the token stays in each browser's own storage.

## One-time setup (about 5 minutes)

1. **Make the private repo.** On github.com: **+** → **New repository**. Name it `daily-brief-state`, set it to **Private**, and tick **Add a README file** so the repo isn't empty. Click **Create repository**.
2. **Make a token.** Open github.com/settings/personal-access-tokens/new.
   - Token name: `Daily Brief sync`
   - Expiration: the longest it offers
   - Repository access: **Only select repositories** → `daily-brief-state`
   - Permissions → Repository permissions → **Contents: Read and write**. Leave everything else alone.
   - Click **Generate token** and copy it (it starts with `github_pat_`).
3. **Connect each device.** Open the page, go to **Read later** → **Sync…**. The username and repository are filled in. Paste the token and tap **Save & test**. It should say "Synced just now".
   - On iPhone, the browser and the home-screen app are separate, so connect both.
   - To get the token onto your phone, paste it into a note, copy it from there, then delete the note.

## Fetch now button (optional)

Once a device is connected, a **Fetch now** button appears at the top right, beside the fetched and reviewed times. It starts the page's build on GitHub right away instead of waiting for the next scheduled run, then reloads the page when it's done (about a minute).

It uses the same token, which needs one more permission. Open github.com/settings/personal-access-tokens, click the **Daily Brief sync** token, then **Edit**:
- Repository access: add `personal-news` (keep `daily-brief-state`).
- Repository permissions → **Actions: Read and write**.
- Save. The token value stays the same, so there's nothing to re-paste.

Without that permission, the button says "Token needs Actions access".

## How it behaves

- Changes save a few seconds after you make them, and again when you leave the page. Opening the page or coming back to it pulls changes from your other devices.
- For each story, the newest action wins: marking read or unread, and saving or removing from Read later.
- When the token expires, the panel says "The token was rejected". Make a new one the same way and paste it in.
- **Disconnect this device** stops syncing on that device. It keeps its local data.
