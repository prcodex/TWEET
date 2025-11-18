#!/usr/bin/env python3
"""
Tweet Enricher with Haiku 4.5 and Duplicate Prevention
- Processes tweets from last 1 hour (not 4)
- Batch size: 50 tweets (not 30)
- Checks for existing enrichment to avoid duplicates
- Uses dedicated Haiku 4.5 API key
"""

import json
import lancedb
import pandas as pd
from datetime import datetime, timedelta
import anthropic
import logging
import time
import os
import sys

# Add the project directory to path
sys.path.append('/home/ubuntu/newspaper_project')

# Import the dedicated Haiku key
try:
    from claude_haiku_key import HAIKU_4_5_API_KEY
except ImportError:
    print("Warning: Could not import dedicated Haiku key, using default")
    HAIKU_4_5_API_KEY = "YOUR_API_KEY_HERE"

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Configuration
HOURS_TO_PROCESS = 1  # Reduced from 4 hours
BATCH_SIZE = 50       # Increased from 30
MAX_RETRIES = 3
RETRY_DELAY = 5

def extract_keywords_with_ai(tweet_text, api_key):
    """Extract meaningful keywords using Claude Haiku 4.5"""
    try:
        client = anthropic.Anthropic(api_key=api_key)
        
        # Language-aware prompt
        prompt = f"""Analyze this tweet and extract keywords.

LANGUAGE RULE: Return keywords in the SAME language as the tweet (Portuguese or English).

Tweet: "{tweet_text}"

Extract 4-6 specific keywords:
- Companies/Organizations (Tesla, Petrobras, Goldman Sachs, etc.)
- People (Jerome Powell, Lula, Trump, etc.)
- Topics (Inflation, Tariffs, Trade, AI, etc.)
- Locations (Brazil, China, USA, etc.)
- Financial concepts

EXCLUDE generic terms like: news, update, breaking, analysis, market

Return ONLY valid JSON:
{{
  "keywords": ["keyword1", "keyword2", "keyword3", "keyword4"],
  "score": 1-10 (based on financial/market relevance)
}}"""

        response = client.messages.create(
            model="claude-3-5-haiku-20241022",  # Using Haiku 4.5
            max_tokens=200,
            temperature=0,
            messages=[{"role": "user", "content": prompt}]
        )
        
        # Parse response
        ai_text = response.content[0].text.strip()
        
        # Clean up markdown if present
        if '```json' in ai_text:
            ai_text = ai_text.split('```json')[1].split('```')[0]
        elif '```' in ai_text:
            ai_text = ai_text.split('```')[1].split('```')[0]
        
        # Extract JSON
        import re
        json_match = re.search(r'\{[^{}]*"keywords"[^{}]*\}', ai_text, re.DOTALL)
        if json_match:
            ai_text = json_match.group(0)
        
        result = json.loads(ai_text)
        
        # Validate
        if 'keywords' not in result:
            result['keywords'] = []
        if 'score' not in result:
            result['score'] = 5
            
        return result
        
    except Exception as e:
        logger.error(f"Error extracting keywords: {e}")
        return {'keywords': [], 'score': 5}

def enrich_tweets():
    """Enrich tweets with duplicate prevention"""
    print("="*80)
    print(f"🤖 TWEET ENRICHER WITH DUPLICATE PREVENTION")
    print(f"Time: {datetime.now()}")
    print(f"Processing window: {HOURS_TO_PROCESS} hour(s)")
    print(f"Batch size: {BATCH_SIZE} tweets")
    print("="*80)
    
    try:
        # Connect to database
        db = lancedb.connect("/mnt/lancedb_clean")
        tweets_table = db.open_table("unified_feed")
        
        # Get tweets
        tweets_df = tweets_table.to_pandas()
        
        # Filter for tweets only
        tweets_df = tweets_df[tweets_df['source_type'] == 'tweet']
        
        # Convert created_at to datetime
        tweets_df['created_at'] = pd.to_datetime(tweets_df['created_at'], errors='coerce', utc=True)
        
        # Get tweets from last hour only (not 4 hours)
        cutoff_time = pd.Timestamp.now(tz='UTC') - pd.Timedelta(hours=HOURS_TO_PROCESS)
        recent_tweets = tweets_df[tweets_df['created_at'] > cutoff_time]
        
        print(f"📊 Found {len(recent_tweets)} tweets in last {HOURS_TO_PROCESS} hour(s)")
        
        # DUPLICATE PREVENTION: Check for missing or poor enrichment
        # Consider a tweet needs enrichment if:
        # 1. No actors/keywords
        # 2. Has generic keywords (just numbers)
        # 3. Has default score (5.0)
        
        def needs_enrichment(row):
            # Check if actors/keywords missing or empty
            if pd.isna(row.get('actors')) or row.get('actors') == '':
                return True
            
            # Check for bad keywords (just numbers)
            actors = str(row.get('actors', ''))
            if actors and all(word.replace('.','').isdigit() or word in ['•', '·'] 
                             for word in actors.split()):
                return True
                
            # Check for default or missing score
            score = row.get('ai_score', 0)
            if score == 0 or score == 5.0:
                return True
                
            # Already enriched properly
            return False
        
        # Filter to only tweets needing enrichment
        to_enrich = recent_tweets[recent_tweets.apply(needs_enrichment, axis=1)]
        
        print(f"🔍 {len(to_enrich)} tweets need enrichment (avoiding {len(recent_tweets)-len(to_enrich)} duplicates)")
        
        if len(to_enrich) == 0:
            print("✅ All recent tweets already enriched!")
            return
        
        # Sort by newest first and take batch
        to_enrich = to_enrich.sort_values('created_at', ascending=False).head(BATCH_SIZE)
        print(f"📦 Processing batch of {len(to_enrich)} tweets")
        
        # Process each tweet
        enriched_count = 0
        skipped_count = 0
        error_count = 0
        
        for idx, tweet in to_enrich.iterrows():
            try:
                tweet_text = tweet.get('content_text', '')
                tweet_id = tweet.get('id', '')
                
                # Double-check this specific tweet hasn't been enriched
                # (in case another process enriched it while we were running)
                current = tweets_table.to_pandas()
                current_tweet = current[current['id'] == tweet_id]
                if len(current_tweet) > 0:
                    current_tweet = current_tweet.iloc[0]
                    if not needs_enrichment(current_tweet):
                        print(f"  ⏭️ Tweet {tweet_id[:8]}... already enriched by another process")
                        skipped_count += 1
                        continue
                
                print(f"  🔄 Enriching tweet {tweet_id[:8]}...")
                
                # Extract keywords with AI
                result = extract_keywords_with_ai(tweet_text[:500], HAIKU_4_5_API_KEY)
                
                # Format keywords
                keywords = result.get('keywords', [])
                keywords_str = ' • '.join(keywords) if keywords else ''
                
                # Update database
                tweets_table.update(
                    where=f"id = '{tweet_id}'",
                    values={
                        'actors': keywords_str,
                        'themes': keywords_str,  # Duplicate for compatibility
                        'ai_score': float(result.get('score', 5)),
                        'enriched_content': tweet_text  # Keep original
                    }
                )
                
                enriched_count += 1
                
                # Rate limiting
                time.sleep(0.5)  # Be nice to the API
                
            except Exception as e:
                logger.error(f"Error enriching tweet {tweet.get('id', 'unknown')}: {e}")
                error_count += 1
                continue
        
        print(f"\n📊 ENRICHMENT COMPLETE:")
        print(f"  ✅ Enriched: {enriched_count} tweets")
        print(f"  ⏭️ Skipped (duplicates): {skipped_count} tweets")
        print(f"  ❌ Errors: {error_count} tweets")
        print("="*80)
        
    except Exception as e:
        logger.error(f"Fatal error in enrichment: {e}")
        print(f"❌ Fatal error: {e}")

if __name__ == "__main__":
    enrich_tweets()
