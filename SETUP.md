# 🚀 Quick Setup Guide

## Prerequisites
- Python 3.10+
- GitHub account
- Anthropic API key

## Installation Steps

### 1. Clone the Repository
```bash
git clone https://github.com/prcodex/TWEET.git
cd TWEET
```

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure API Keys

#### Option A: Environment Variables
```bash
export HAIKU_4_5_API_KEY="your-api-key-here"
export ANTHROPIC_API_KEY="your-api-key-here"
```

#### Option B: Create .env File
```bash
cp .env.example .env
# Edit .env with your API keys
```

#### Option C: Python Config
```python
# Create claude_haiku_key.py
HAIKU_4_5_API_KEY = "your-api-key-here"
```

### 4. Database Setup
```bash
# Create database directory
mkdir -p /mnt/lancedb_clean
```

### 5. Run the Application
```bash
# Start web interface
python tweet_only_8546.py

# Application runs on http://localhost:8546
```

### 6. Setup Cron Jobs (Optional)
```bash
# Add to crontab for automation
crontab -e

# Add these lines:
*/15 * * * * cd /path/to/TWEET && python3 twitter_fetch_to_ebs_tracker.py
3,18,33,48 * * * * cd /path/to/TWEET && python3 tweet_enricher_entities.py
6,21,36,51 * * * * cd /path/to/TWEET && python3 tweet_junk_classifier_ebs.py
```

## Testing
```bash
# Test the API endpoint
curl http://localhost:8546/api/feed

# Check enrichment
python tweet_enricher_entities.py
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| No API key | Set HAIKU_4_5_API_KEY environment variable |
| Database error | Ensure /mnt/lancedb_clean exists and is writable |
| Port in use | Change PORT in config or use different port |
| No tweets | Check twitter_fetch logs, verify credentials |

## Support
Open an issue on GitHub for help.
