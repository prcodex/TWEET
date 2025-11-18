# Example Configuration File
# Copy to config.py and fill in your values

# API Keys
ANTHROPIC_API_KEY = "your-anthropic-api-key-here"
HAIKU_4_5_API_KEY = "your-haiku-4-5-key-here"

# Database
LANCEDB_PATH = "/mnt/lancedb_clean"
TABLE_NAME = "unified_feed"

# Processing
BATCH_SIZE = 50
HOURS_TO_PROCESS = 1
JUNK_THRESHOLD = 3

# Web Interface
PORT = 8546
HOST = "0.0.0.0"
DEBUG = False
