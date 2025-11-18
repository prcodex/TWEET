#!/usr/bin/env python3
'''
Smart Junk Classifier for Tweets
- Junks tweets with scores 1-3
- Ignores score 0 (unenriched) tweets
- Runs 10 minutes after enricher for proper timing
'''

import lancedb
import pandas as pd
import time
from datetime import datetime, timedelta
from datetime import datetime

EBS_DB = "/mnt/lancedb_clean"
JUNK_THRESHOLD = 3  # auto-junk scores 1-3
DELAY_SECONDS = 2   # Respect 2-second rule for safe LanceDB updates


def main():
    print("=" * 80)
    print("SMART TWEET JUNK CLASSIFIER")
    print("=" * 80)
    print(f"Time: {datetime.now()}")
    print(f"Database: {EBS_DB}")
    print(f"Rules:")
    print(f"  • Score 0: KEEP (unenriched)")
    print(f"  • Score 1-3: AUTO-JUNK")
    print(f"  • Score 4+: KEEP")
    print("")

    db = lancedb.connect(EBS_DB)
    table = db.open_table('unified_feed')
    df = table.to_pandas()

    # Find candidates: tweets with AI score 1-3 that aren't already junk
    # IMPORTANT: Excludes score 0 (unenriched tweets)
    candidates = df[
        (df['source_type'] == 'tweet') &
        (df['ai_score'] >= 1) &  # Changed from > 0 to >= 1 for clarity
        (df['ai_score'] <= JUNK_THRESHOLD) &
        (df['is_junk'] == False)
    ].sort_values('ai_score')

    # Count unenriched tweets for reporting
    unenriched = df[
        (df['source_type'] == 'tweet') &
        ((df['ai_score'] == 0) | df['ai_score'].isna())
    ]
    
    print(f"📊 Status:")
    print(f"  • Unenriched tweets (score 0): {len(unenriched)} - KEEPING")
    print(f"  • Low-score tweets (1-3) to junk: {len(candidates)}")
    print("")

    if len(candidates) == 0:
        print("✅ No tweets to auto-junk")
        print(f"   {len(unenriched)} unenriched tweets waiting for enrichment")
        print("=" * 80)
        return

    print("📋 Tweets to be auto-junked (score 1-3):")
    for _, tweet in candidates.head(10).iterrows():  # Show first 10
        author = str(tweet.get('author') or 'Unknown')[:20]
        title = str(tweet.get('content_text') or tweet.get('title') or '')[:60]
        score = tweet.get('ai_score', 0)
        print(f"  🗑️  Score {score:.1f} | @{author:20s} | {title}")
    if len(candidates) > 10:
        print(f"  ... and {len(candidates) - 10} more")
    print("")

    junked = 0
    errors = 0
    
    for _, tweet in candidates.iterrows():
        tweet_id = tweet['id']
        try:
            # Update to mark as junk
            table.update(
                where=f"id = '{tweet_id}'",
                values={'is_junk': True}
            )
            time.sleep(DELAY_SECONDS)
            junked += 1
            if junked % 5 == 0:
                print(f"  ✅ Junked {junked}/{len(candidates)}...")
        except Exception as exc:
            print(f"  ❌ Error junking {tweet_id}: {exc}")
            errors += 1

    print("")
    print("=" * 80)
    print(f"✅ Auto-junked {junked}/{len(candidates)} tweets (scores 1-3)")
    print(f"📌 Kept {len(unenriched)} unenriched tweets (score 0)")
    if errors > 0:
        print(f"⚠️  Errors: {errors}")
    print("")
    print("💡 Notes:")
    print("   • Junked tweets appear in Tweet Junk view")
    print("   • Unenriched tweets stay in feed for future enrichment")
    print("   • Runs 10 minutes after enricher for proper timing")
    print("=" * 80)


if __name__ == '__main__':
    main()
