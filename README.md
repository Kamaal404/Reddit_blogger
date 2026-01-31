# BuildYour.Stream Reddit Blogger

Automated Streamlit control panel for BuildYour.Stream. Draft registrar takedown emails or long-form marketing blogs powered by OpenRouter-hosted LLMs, then syndicate blog posts directly to Reddit communities with flair-aware automation.

## Features
- **Dual content modes** – Takedown email drafter and World Cup-ready blog generator.
- **Registrar intelligence** – WHOIS/RDAP lookups plus DuckDuckGo snippets feed each takedown prompt.
- **OpenRouter-native** – Bring any supported model; sliders expose token limits, tone, and length targets.
- **Reddit autoposting** – Manage subreddit lists, load flair templates via Reddit API, and push Markdown posts straight to each community.
- **Configurable dossiers** – `stream.md` stores core company messaging so every blog stays on-brand.

## Requirements
All Python dependencies live in [requirement.txt](requirement.txt). Install them with:

```bash
python -m venv venv
venv\Scripts\activate  # or source venv/bin/activate on macOS/Linux
pip install -r requirement.txt
```

## Environment Variables
Create a `.env` file (already gitignored) with the following keys:

```
OPENROUTER_API_KEY="..."
REDDIT_CLIENT_ID="..."
REDDIT_CLIENT_SECRET="..."
REDDIT_USERNAME="..."
REDDIT_PASSWORD="..."
REDDIT_USER_AGENT="buildyourstream-app by u/<handle>"
# Optional default flair fallbacks
REDDIT_FLAIR_TEXT="Approved"
REDDIT_FLAIR_ID="template-id"
```

You can also set subreddit-specific flair overrides via `REDDIT_FLAIR_TEXT_<SUBREDDIT>` / `REDDIT_FLAIR_ID_<SUBREDDIT>` (replace `<SUBREDDIT>` with uppercase letters only).

Example `.env.example` you can copy:

```
OPENROUTER_API_KEY="sk-or-12345"
REDDIT_CLIENT_ID="myredditapp"
REDDIT_CLIENT_SECRET="supersecret"
REDDIT_USERNAME="YourRedditHandle"
REDDIT_PASSWORD="StrongPassword"
REDDIT_USER_AGENT="buildyourstream-app by u/YourRedditHandle"
REDDIT_FLAIR_TEXT="Approved Partner"
REDDIT_FLAIR_ID="12345678-abcd"
REDDIT_FLAIR_TEXT_SPORTSBIZ="Media Opportunity"
REDDIT_FLAIR_ID_SPORTSBIZ="abcd-9876"
```

## Running the App

```bash
streamlit run copyright.py
```

1. Open the sidebar and paste your OpenRouter API key.
2. Pick **Takedown request** or **Website blog** to expose the relevant inputs.
3. Provide domain/reason (takedown) or keywords/CTA/tone (blog).
4. For Reddit syndication, add your API credentials plus subreddits in the Reddit expander.
5. Click **Generate** to produce the draft and optionally post it.

## Content Sources
- **`stream.md`** – Company dossier consumed by the blog prompts.
- **`subreddits.json`** – Persistent storage of subreddit handles managed inside the UI. Commit this file so other contributors get the same target list.

## Deploying to GitHub
1. Fork or clone `https://github.com/Kamaal404/Reddit_blogger.git`.
2. Copy this project’s files (`copyright.py`, `README.md`, `requirement.txt`, `stream.md`, `subreddits.json`, and any assets) into the repo.
3. Commit your changes:
   ```bash
   git add .
   git commit -m "Add BuildYour.Stream Reddit blogger app"
   git push origin main  # or your feature branch
   ```

## Folder Structure
```
.
├── README.md
├── requirement.txt
├── copyright.py
├── stream.md
├── subreddits.json
└── .env               # local secrets (ignored)
```
