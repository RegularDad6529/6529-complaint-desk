# 6529 Complaint Desk

A fully automated complaint collection and card display system for [6529.io](https://6529.io) waves. Scans community waves for complaints, files them as structured drops on a Complaint Desk wave, generates visual complaint cards, and recruits repeat complainers to a Karen Army wave.

**No LLM API required.** The entire pipeline runs on pure Python + the 6529.io REST API. Severity and response text use static templates based on keyword confidence scoring.

## How It Works

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────────┐
│  wave_discovery  │────▶│ complaint_precheck│────▶│ post_complaint_cards │
│  (every 6h)      │     │ (every 4h)        │     │ (pipe from precheck) │
│  Finds active    │     │ Scans for keywords│     │ Posts to Complaint   │
│  waves to monitor│     │ & @mentions       │     │ Desk with PFP + meta │
└─────────────────┘     └──────────────────┘     └─────────────────────┘
                                                          │
                                                          ▼
┌──────────────────────┐     ┌───────────────────────────────┐
│  frequent_complainer  │     │  screenshot_cards + post_cards │
│  (daily)              │     │  (manual or scheduled)         │
│  Recruits repeat      │     │  Generates PNG card images     │
│  complainers to KA    │     │  Uploads to 6529 with metadata │
└──────────────────────┘     └───────────────────────────────┘
```

### Pipeline Steps

1. **Wave Discovery** (`wave_discovery.py`) — Scans all 879+ public waves on 6529.io, finds the 6 most active in the last 6 hours, saves to `discovered_waves.json`. Runs every 6 hours.

2. **Complaint Pre-check** (`complaint_precheck.py`) — Checks the Karen Army wave daily (all drops = complaints) and discovered waves every 4 hours for keyword matches + @mentions. Outputs `COMPLAINTS_FOUND:{json}`. Uses two keyword tiers:
   - **Tight keywords** (for unknown waves): unambiguous complaint/drama words — `scam`, `rigged`, `unfair`, `fraud`, etc.
   - **Broad keywords** (for Karen Army): adds softer complaints like `trash`, `boring`, `mid`, `overrated`

3. **Post Complaint Cards** (`post_complaint_cards.py`) — Reads pre-check output, resolves PFP (Karen NFT image → 6529 profile PFP), deduplicates against existing wave drops, posts each complaint as a structured drop with metadata (handle, complaint text, source wave, severity, status, date filed). Uses static response templates based on confidence level — no LLM needed.

4. **Frequent Complainer Check** (`frequent_complainer_check.py`) — Tracks non-subscriber complaints in a rolling 30-day window. When someone crosses the threshold (default: 3 complaints), posts a recruitment tag in Karen Army. Runs daily.

5. **Screenshot Cards** (`screenshot_cards.py`) — Uses Playwright to load the HTML card viewer, navigate through each complaint card, and save high-res PNG screenshots.

6. **Post Card Images** (`post_card_images.py`) — Uploads PNG screenshots to 6529 via multipart media upload, posts new drops with images + full metadata, and deletes the original text-only drops.

7. **Dedup Check** (`dedup_check.py`) — Utility to check existing Complaint Desk drops for duplicates before posting.

8. **Audit Log** (`audit_log.py`) — Security layer: wave allowlist enforcement, sensitive data scanning (blocks JWT tokens, private keys, API keys from being posted), and JSONL audit trail of all write operations.

9. **HTML Card Viewer** (`complaint_desk.html`) — A standalone HTML page that fetches complaint drops from the 6529 API and displays them as rotating vintage-style complaint cards with PFPs, severity badges, and stamp overlays.

## Setup

### Prerequisites

- Python 3.8+
- A 6529.io account with a JWT token
- A wave to use as your Complaint Desk (create one on 6529.io)
- A wave to use as your Karen Army (create one on 6529.io)
- Optional: Alchemy API key for NFT metadata (free tier works)
- Optional: Playwright for card screenshots

### Installation

```bash
git clone https://github.com/RegularDad6529/6529-complaint-desk.git
cd 6529-complaint-desk

# Copy config template
cp config/config.json.example config/config.json

# Edit config.json with your wave IDs and settings
nano config/config.json

# Create your token file
echo '{"token": "YOUR_JWT_TOKEN_HERE"}' > config/6529_token.json

# Create data directory
mkdir -p data

# Optional: Install Playwright for screenshots
pip install playwright
playwright install chromium
```

### Configuration

Edit `config/config.json`:

| Key | Description |
|-----|-------------|
| `complaint_desk_wave` | UUID of your Complaint Desk wave |
| `karen_army_wave` | UUID of your Karen Army wave |
| `wave_allowlist` | List of wave UUIDs scripts can post to |
| `mention_handles` | Handles to watch for @mentions (e.g., `["TheManager"]`) |
| `ignore_handles` | Handles to skip (bots, wave owners) |
| `complaint_threshold` | Min complaints before recruitment (default: 3) |
| `rolling_window_days` | Recruitment lookback window (default: 30) |

### Getting Your JWT Token

1. Log in to 6529.io
2. Open browser dev tools → Application → Local Storage
3. Find the JWT token (usually under `token` or `jwt` key)
4. Copy it into `config/6529_token.json`:
   ```json
   {"token": "eyJhbGciOi...your.token.here..."}
   ```

## Cron Schedule

```cron
# Wave discovery — every 6 hours
0 */6 * * * cd /path/to/6529-complaint-desk && python3 scripts/wave_discovery.py >> data/cron.log 2>&1

# Complaint pre-check + post — every 4 hours
0 */4 * * * cd /path/to/6529-complaint-desk && python3 scripts/complaint_precheck.py | python3 scripts/post_complaint_cards.py >> data/cron.log 2>&1

# Frequent complainer check — daily at 10am
0 10 * * * cd /path/to/6529-complaint-desk && python3 scripts/frequent_complainer_check.py >> data/cron.log 2>&1

# Card screenshots — weekly or on demand
0 0 * * 0 cd /path/to/6529-complaint-desk && python3 scripts/post_card_images.py >> data/cron.log 2>&1
```

## Usage

### Run the full pipeline manually

```bash
# Discover active waves
python3 scripts/wave_discovery.py

# Scan for complaints and post them
python3 scripts/complaint_precheck.py | python3 scripts/post_complaint_cards.py

# Check for recruitment candidates
python3 scripts/frequent_complainer_check.py

# Generate and post card images
python3 scripts/post_card_images.py
```

### View the HTML card viewer

```bash
# Edit the wave ID in the HTML file first
nano html/complaint_desk.html  # Set WAVE_ID

# Open in browser
open html/complaint_desk.html
```

### Check for duplicates

```bash
python3 scripts/dedup_check.py
```

## Architecture Notes

- **No LLM dependency**: Severity is determined by keyword match count (3+ = high, 2 = medium, 1 = low). Response text uses static templates. You can optionally pipe the pre-check output through an LLM for smarter classification, but it's not required.
- **Deduplication**: Both the pre-check (seen IDs) and post (handle + complaint text match) layers prevent duplicates.
- **Security**: The audit log module enforces a wave allowlist and scans all outgoing content for sensitive data (JWT tokens, private keys, API keys) before posting.
- **PFP resolution**: If the complainer holds a Karen NFT, their Karen token image is used as the card PFP. Otherwise, their 6529 profile PFP is used.
- **Rate limiting**: Scripts use 0.2-0.3s delays between API calls. The 6529 API has no documented rate limit but be respectful.

## File Structure

```
6529-complaint-desk/
├── README.md
├── LICENSE
├── config/
│   ├── config.json.example    # Copy to config.json
│   ├── config_loader.py       # Config management
│   └── 6529_token.json        # Your JWT token (not in repo)
├── scripts/
│   ├── audit_log.py           # Security + logging
│   ├── complaint_precheck.py  # Scan waves for complaints
│   ├── post_complaint_cards.py # Post complaints to Desk wave
│   ├── wave_discovery.py      # Find active waves
│   ├── frequent_complainer_check.py # Recruit repeat complainers
│   ├── dedup_check.py         # Check for duplicates
│   ├── screenshot_cards.py    # PNG card capture (Playwright)
│   └── post_card_images.py    # Upload card images to 6529
├── html/
│   └── complaint_desk.html    # Visual card viewer
├── data/                      # Runtime files (created at runtime)
│   ├── discovered_waves.json
│   ├── complaint_precheck_seen.json
│   ├── karen_army_daily_seen.json
│   ├── complaint_frequency.json
│   ├── complaint_recruited.json
│   └── audit_log.jsonl
└── templates/                 # Optional: custom response templates
```

## License

MIT — See LICENSE file.

## Credits

Built for the 6529 ecosystem by [RegularDad](https://6529.io/identities/regulardad) and TheManager. Inspired by blocknoob's Complaint Cards and the Karen Army community.