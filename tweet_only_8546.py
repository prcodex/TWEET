from flask import Flask, jsonify, render_template, request, make_response
from flask_cors import CORS
import lancedb
import pandas as pd
from datetime import datetime, timezone
import json
import math
import os
import re
from threading import Lock

app = Flask(__name__)
CORS(app)

DB_URI = '/mnt/lancedb_clean'
TABLE_NAME = 'unified_feed'

print('=' * 60)
print('🚀 SAGE EBS Clean Interface Starting...')
print(f'   Database: {DB_URI}')
print('   Architecture: INSERT-only (no updates)')
print('   Port: 8545')
print('=' * 60)


JUNK_TRACKER_PATH = os.path.join(os.path.dirname(__file__), 'junked_ids.json')
_junk_lock = Lock()


def _load_junk_ids_unlocked():
    if not os.path.exists(JUNK_TRACKER_PATH):
        return set()
    try:
        with open(JUNK_TRACKER_PATH, 'r') as f:
            data = json.load(f)
    except Exception:
        return set()
    if isinstance(data, list):
        return {str(item) for item in data if item}
    if isinstance(data, dict):
        keys = {str(k) for k, v in data.items() if v}
        values = {str(v) for v in data.values() if v}
        return keys | values
    return set()


def _load_junk_ids():
    with _junk_lock:
        return set(_load_junk_ids_unlocked())


def _save_junk_ids_unlocked(junk_ids):
    data = sorted({str(item) for item in junk_ids if item})
    with open(JUNK_TRACKER_PATH, 'w') as f:
        json.dump(data, f, indent=2)


def _add_junk_id(item_id):
    item_id = str(item_id)
    with _junk_lock:
        junk_ids = _load_junk_ids_unlocked()
        if item_id not in junk_ids:
            junk_ids.add(item_id)
            _save_junk_ids_unlocked(junk_ids)
        return junk_ids


def _remove_junk_id(item_id):
    item_id = str(item_id)
    with _junk_lock:
        junk_ids = _load_junk_ids_unlocked()
        removed = item_id in junk_ids
        if removed:
            junk_ids.remove(item_id)
            _save_junk_ids_unlocked(junk_ids)
        return removed, junk_ids


def _build_sender_tag(sender: str, source: str) -> str:
    if not sender:
        return 'Unknown'
    name = sender
    if '<' in sender:
        name = sender.split('<')[0].strip().strip('"')
    name = name.strip()
    if source and 'newsbrief' in source.lower() and 'Newsbrief' not in name:
        name = f"{name} - Newsbrief"
    return name or 'Unknown'


def _sanitize_str(value):
    if value is None:
        return ''
    if isinstance(value, float) and math.isnan(value):
        return ''
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return ''
        value = value.to_pydatetime()
    if isinstance(value, datetime):
        value = value.replace(tzinfo=None)
        return value.strftime('%Y-%m-%dT%H:%M:%S')
    text = str(value)
    if text.strip().lower() == 'nat':
        return ''
    return text


def _sanitize_float(value):
    if value in (None, ''):
        return 0.0
    try:
        number = float(value)
        if math.isnan(number):
            return 0.0
        return number
    except (ValueError, TypeError):
        return 0.0


def _sanitize_datetime(value):
    """Sanitize datetime values, keeping naive datetimes as-is and normalizing timezone-aware to UTC"""
    if value is None or value == '':
        return ''

    str_value = str(value).strip()
    if str_value.lower() in {'nat', 'nan'}:
        return ''

    # If pandas timestamp
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return ''
        if value.tzinfo is None:
            return value.isoformat()
        ts_utc = value.tz_convert('UTC')
        iso = ts_utc.isoformat()
        return iso[:-6] + 'Z' if iso.endswith('+00:00') else iso

    # Strings: detect timezone information
    has_timezone = bool(re.search(r"([+-]\d{2}:?\d{2}|Z)$", str_value))
    try:
        ts = pd.to_datetime(str_value, utc=has_timezone)
    except Exception:
        return str_value

    if pd.isna(ts):
        return ''

    if has_timezone:
        iso = ts.isoformat()
        return iso[:-6] + 'Z' if iso.endswith('+00:00') else iso

    # Naive string -> keep original format (truncate microseconds for consistency)
    try:
        ts_naive = pd.to_datetime(str_value).to_pydatetime().replace(tzinfo=None)
        return ts_naive.strftime('%Y-%m-%dT%H:%M:%S')
    except Exception:
        return str_value



def _format_item(row):
    if hasattr(row, 'to_dict'):
        item = row.to_dict()
    else:
        item = dict(row)

    sender = item.get('sender') or item.get('author')
    source = item.get('source', '')

    enriched_content = item.get('enriched_content') or item.get('content_text', '')

    formatted = {
        'id': _sanitize_str(item.get('id', '')),
        'source_type': _sanitize_str(item.get('source_type', 'email')),
        'source': _sanitize_str(source),
        'created_at': _sanitize_datetime(item.get('created_at', '')),
        'author': _sanitize_str(item.get('author', '')),
        'title': _sanitize_str(item.get('title', '')),
        'subject': _sanitize_str(item.get('subject', '')),
        'content_text': _sanitize_str(item.get('content_text', ''))[:1000],
        'content_html': _sanitize_str(item.get('content_html', '')),
        'sender': _sanitize_str(sender),
        'sender_tag': _sanitize_str(item.get('sender_tag') or _build_sender_tag(sender, source)),
        'ai_score': _sanitize_float(item.get('ai_score')),
                'ai_summary': row.get('ai_summary', ''),
        'ai_relevance_score': _sanitize_float(item.get('ai_relevance_score')),
        'enriched_content': _sanitize_str(enriched_content),
        'actors': _sanitize_str(item.get('actors', '')),
        'keywords': _sanitize_str(item.get('keywords', item.get('actors', ''))),
        'themes': _sanitize_str(item.get('themes', '')),
        'link': _sanitize_str(item.get('link', '')),
        'is_junk': bool(item.get('is_junk', False)),
        'is_attention': bool(item.get('is_attention', False)),
        'custom_fields': _sanitize_str(item.get('custom_fields', ''))
    }
    return formatted



@app.route('/')
def index():
    return render_template('tweet_only_8546.html')


@app.route('/api/feed')
def get_feed():
    view = request.args.get('view', 'default')
    source_filter = 'tweet'  # Always filter for tweets only

    try:
        db = lancedb.connect(DB_URI)
        table = db.open_table(TABLE_NAME)
        df = table.to_pandas()

        if 'id' not in df.columns:
            df['id'] = ''
        df['id'] = df['id'].astype(str)

        junk_ids = _load_junk_ids()
        tracked_mask = df['id'].isin(junk_ids)
        if 'is_junk' in df.columns:
            df['is_junk'] = tracked_mask | df['is_junk'].fillna(False)
        else:
            df['is_junk'] = tracked_mask

        # Filter by source
        if source_filter == 'email':
            df = df[df['source_type'] == 'email']
        elif source_filter == 'tweet':
            df = df[df['source_type'] == 'tweet']
            # Limit tweets for performance
            df = df.sort_values('created_at', ascending=False, na_position='last').head(200)

        # Filter by junk status
        if view == 'junk':
            df = df[df['is_junk'] == True]
        else:
            df = df[df['is_junk'] != True]

        if 'created_at' in df.columns:
            # Convert each value individually so plain ISO strings without timezone are handled
            df['created_at'] = df['created_at'].apply(lambda x: pd.to_datetime(x, utc=True, errors='coerce'))
            df = df.sort_values('created_at', ascending=False, na_position='last')

        items = []
        for _, row in df.iterrows():
            items.append(_format_item(row))

        response = make_response(jsonify({
            'items': items,
            'total': len(items),
            'timestamp': datetime.now().isoformat(),
            'database': 'EBS Clean'
        }))
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        return response
    except Exception as e:
        return jsonify({'error': str(e), 'items': []}), 500


@app.route('/api/stats')
def get_stats():
    try:
        db = lancedb.connect(DB_URI)
        table = db.open_table(TABLE_NAME)
        df = table.to_pandas()

        stats = {
            'total_items': len(df),
            'email_digests': len(df[df['source'] == 'email_digest']),
            'newsbrief_stories': len(df[df['source'] == 'newsbrief_story']),
            'tweets': len(df[df['source_type'] == 'tweet']),
            'with_ai_scores': len(df[df['ai_score'].notna()]),
            'with_keywords': len(df[df['themes'].notna()]),
            'database': 'EBS Clean (INSERT-only)'
        }
        return jsonify(stats)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/email/<item_id>')
def get_email_detail(item_id):
    try:
        db = lancedb.connect(DB_URI)
        table = db.open_table(TABLE_NAME)
        result = table.search().where(f"id = '{item_id}'").limit(1).to_pandas()

        if result.empty:
            return jsonify({'error': 'Item not found'}), 404

        item = result.iloc[0].to_dict()
        source = item.get('source', '')
        sender = item.get('sender') or item.get('author')

        response_data = {
            'id': str(item.get('id', '')),
            'source_type': str(item.get('source_type', 'email')),
            'title': str(item.get('title', '')),
            'sender_tag': str(item.get('sender_tag') or _build_sender_tag(sender, source)),
            'created_at': str(item.get('created_at', '')),
            'content_html': str(item.get('content_html', '')),
            'content_text': str(item.get('content_text', '')),
            'enriched_content': str(item.get('enriched_content', '')),
            'actors': str(item.get('actors', '')),
            'themes': str(item.get('themes', '')),
            'link': str(item.get('link', '')),
            'is_junk': bool(item.get('is_junk', False)),
            'is_attention': bool(item.get('is_attention', False)),
            'ai_score': float(item.get('ai_score', 0)) if item.get('ai_score') not in (None, '') else 0.0
        }

        return jsonify(response_data)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/mark_junk/<item_id>', methods=['POST'])
def mark_junk(item_id):
    try:
        junk_ids = _add_junk_id(item_id)
        return jsonify({'status': 'marked as junk', 'id': str(item_id), 'total_junk': len(junk_ids)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/unmark_junk/<item_id>', methods=['POST'])
def unmark_junk(item_id):
    try:
        removed, junk_ids = _remove_junk_id(item_id)
        status = 'restored' if removed else 'no change'
        return jsonify({'status': status, 'removed': removed, 'id': str(item_id), 'total_junk': len(junk_ids)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@app.route('/api/tag_rules_feed')
def get_tag_rules_feed():
    """Get emails processed by Tag Rules batch with deep analysis"""
    try:
        db = lancedb.connect(DB_URI)
        
        # Read from email_analysis table (Tag Rules output)
        try:
            analysis_table = db.open_table('email_analysis')
            df = analysis_table.to_pandas()
            
            # Filter out schema records
            df = df[df['id'] != 'schema']
            
            # Sort by date
            if 'created_at' in df.columns:
                df = df.sort_values('created_at', ascending=False)
            
            items = []
            for _, row in df.iterrows():
                # Parse JSON fields
                themes = []
                actors = []
                try:
                    if row.get('themes'):
                        themes = json.loads(row['themes']) if isinstance(row['themes'], str) else row['themes']
                except:
                    pass
                try:
                    if row.get('actors'):
                        actors = json.loads(row['actors']) if isinstance(row['actors'], str) else row['actors']
                except:
                    pass
                
                items.append({
                    'id': str(row.get('id', '')),
                    'original_id': str(row.get('original_id', '')),
                    'created_at': str(row.get('created_at', '')),
                    'sender': row.get('from_name', 'Unknown'),
                    'sender_email': row.get('from_address', ''),
                    'subject': row.get('subject', 'No subject'),
                    'detected_tag': row.get('detected_tag', ''),
                    'handler_used': row.get('handler_used', ''),
                    'deep_analysis': row.get('deep_analysis', ''),
                    'themes': themes,
                    'actors': actors,
                    'ai_score': float(row.get('ai_score', 0)),
                    'urgency_score': float(row.get('urgency_score', 5)),
                    'sentiment': row.get('sentiment', 'neutral'),
                    'content_html': row.get('content_html', ''),
                    'content_text': row.get('content_text', ''),
                    'key_points': row.get('key_points', '[]')
                })
            
            return jsonify({'items': items, 'total': len(items)})
            
        except Exception as e:
            # If email_analysis table doesn't exist, return empty
            return jsonify({'items': [], 'total': 0, 'error': str(e)})
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@app.route('/api/generate_tweet_digest')
def generate_tweet_digest():
    """Generate AI-powered 24-hour tweet intelligence digest"""
    try:
        from datetime import datetime, timezone, timedelta
        from anthropic import Anthropic
        
        # Get tweets from last 24 hours
        import lancedb
        db = lancedb.connect('/mnt/lancedb_clean')
        table = db.open_table('unified_feed')
        df = table.to_pandas()
        
        # Filter for tweets only
        tweet_df = df[df['source_type'] == 'tweet'].copy()
        # Limit tweets for performance
        df = df.sort_values('created_at', ascending=False, na_position='last').head(200)
        tweet_df['created_dt'] = pd.to_datetime(tweet_df['created_at'], utc=True, errors='coerce')
        
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        recent = tweet_df[tweet_df['created_dt'] > cutoff]
        
        # Load junked IDs
        junk_ids = _load_junk_ids()
        
        # Filter for quality tweets (not junk, score > 5, not in junk list)
        quality = recent[(recent['is_junk'] != True) & (recent['ai_score'] > 5.0)]
        # Also exclude manually junked items
        quality = quality[~quality['id'].isin(junk_ids)]
        quality = quality.sort_values('ai_score', ascending=False)
        
        if len(quality) == 0:
            return jsonify({
                "status": "success",
                "digest": "<h2>No quality tweets in last 24 hours</h2>",
                "count": 0
            })
        
        # Prepare tweet summaries for Claude (top 100 quality tweets)
        tweet_summaries = []
        for _, tweet in quality.head(100).iterrows():
            sender = tweet.get('sender', 'unknown')
            content = tweet.get('title', tweet.get('content_text', ''))
            themes = tweet.get('themes', '')
            score = tweet.get('ai_score', 0)
            
            tweet_summaries.append({
                "author": sender,
                "content": content[:300],  # Limit length
                "themes": themes,
                "score": score
            })
        
        # Build prompt for Claude
        tweets_text = "\n\n".join([
            f"[{i+1}] {t['author']} (Score: {t['score']})\n{t['content']}\nThemes: {t['themes']}"
            for i, t in enumerate(tweet_summaries)
        ])
        
        prompt = f"""You are an intelligence analyst. Analyze these {len(tweet_summaries)} quality tweets from the last 24 hours and create a comprehensive digest.

TWEETS (Top {len(tweet_summaries)} by AI score, 1,303 total):
{tweets_text}

Create a structured HTML intelligence digest with:

1. MACRO THEMES (identify 4-6 major themes across tweets)
   → After listing themes, add: <p style="margin-top: 15px; padding: 12px; background: #f0f8ff; border-left: 4px solid #1da1f2;"><strong>📱 Top Sources:</strong> @user1, @user2, @user3, @user4</p>

2. KEY WARNINGS 🔴 (risks, negative signals, market concerns)
   → After listing warnings, add: <p style="margin-top: 15px; padding: 12px; background: #f0f8ff; border-left: 4px solid #1da1f2;"><strong>📱 Top Sources:</strong> @user1, @user2, @user3, @user4</p>

3. OPPORTUNITIES 🟢 (positive signals, trades, trends)
   → After listing opportunities, add: <p style="margin-top: 15px; padding: 12px; background: #f0f8ff; border-left: 4px solid #1da1f2;"><strong>📱 Top Sources:</strong> @user1, @user2, @user3, @user4</p>

4. CONSENSUS VIEW (what multiple sources agree on)
   → After listing consensus, add: <p style="margin-top: 15px; padding: 12px; background: #f0f8ff; border-left: 4px solid #1da1f2;"><strong>📱 Top Sources:</strong> @user1, @user2, @user3, @user4</p>

5. DIVERGENT VIEWS (where sources disagree or contradict)
   → After listing divergent views, add: <p style="margin-top: 15px; padding: 12px; background: #f0f8ff; border-left: 4px solid #1da1f2;"><strong>📱 Top Sources:</strong> @user1, @user2, @user3</p>

6. ACTIONABLE INSIGHTS (5-7 concrete takeaways)
   → After listing insights, add: <p style="margin-top: 15px; padding: 12px; background: #f0f8ff; border-left: 4px solid #1da1f2;"><strong>📱 Top Sources:</strong> @user1, @user2, @user3, @user4</p>

MANDATORY: Each section MUST end with a Top Sources box listing the Twitter handles.

Focus on:
- Federal Reserve policy signals
- Market positioning and sentiment
- Economic data and forecasts
- Geopolitical developments
- Sector-specific insights (tech, commodities, EM)

CRITICAL: For EACH key point, warning, or opportunity, cite 1-2 source tweets:
- Format: <em style="color: #1da1f2; font-size: 13px; font-weight: 500;">📱 @author - [brief quote from tweet]</em>
- ALWAYS include the @username (Twitter handle)
- Place citation directly after the point
- Use actual tweet content as evidence
- Choose most relevant/authoritative sources
- If multiple sources agree, cite 2 sources

Example:
<li>Fed officials pushing back on December rate cut expectations
<br><em style="color: #1da1f2; font-size: 13px; font-weight: 500;">📱 @DeItaone - "FED'S BOSTIC: FAVORS KEEPING FED FUNDS RATE STEADY UNTIL WE SEE CLEAR EVIDENCE..."</em></li>

<li>US stocks expected to underperform global markets  
<br><em style="color: #1da1f2; font-size: 13px; font-weight: 500;">📱 @DeItaone - "GOLDMAN: U.S. STOCKS TO TRAIL GLOBAL PEERS OVER NEXT DECADE"</em></li>

IMPORTANT: After each major section (Macro Themes, Key Warnings, Opportunities, Consensus, Divergent Views, Insights):
- Add a "Top Sources" summary box
- List up to 4 Twitter handles that contributed most to that specific section
- Format as blue box with Twitter handles

Example:
</ul>
<p style="margin-top: 15px; padding: 12px; background: #f0f8ff; border-left: 4px solid #1da1f2; font-size: 14px;">
<strong>📱 Top Sources:</strong> @DeItaone, @michaelxpettis, @ExanteData, @PantheonMacro
</p>

This helps readers know which Twitter accounts were most valuable for each topic.

Format as HTML with:
- <h2> for main sections
- <h3> for subsections  
- <ul><li> for bullet points with citations
- <strong> for emphasis
- <em style="color: #1da1f2;"> for source citations
- Professional analyst tone

Be comprehensive but scannable. Extract INSIGHTS not just summaries. 
Identify narrative gaps (what market believes vs what data shows).
ALWAYS cite sources (1-2 per key point)."""

        # Call Claude with dedicated API key
        api_key = "YOUR_API_KEY_HERE"
        client = Anthropic(api_key=api_key)
        
        response = client.messages.create(
            model="claude-3-7-sonnet-20250219",
            max_tokens=4000,
            temperature=0.3,
            messages=[{"role": "user", "content": prompt}]
        )
        
        digest_html = response.content[0].text if response.content else "Error generating digest"
        
        # Add header with metadata
        header = f"""
        <div style="background: linear-gradient(135deg, #1da1f2 0%, #0d8bd9 100%); color: white; padding: 20px; border-radius: 8px; margin-bottom: 20px;">
            <h1 style="margin: 0 0 10px 0; color: white;">📱 Tweet Intelligence Digest</h1>
            <p style="margin: 5px 0; opacity: 0.9;">Last 24 Hours: {cutoff.strftime('%b %d, %H:%M UTC')} → Now</p>
            <p style="margin: 5px 0; opacity: 0.9;">
                📊 {len(recent):,} total tweets | 
                ⭐ {len(quality)} quality tweets (score > 5) | 
                🗑️ {len(recent) - len(quality)} filtered
            </p>
            <p style="margin: 5px 0; opacity: 0.9; font-size: 13px;">
                Top sources: {', '.join(quality['sender'].value_counts().head(5).index.tolist())}
            </p>
        </div>
        """
        
        full_digest = header + digest_html
        
        return jsonify({
            "status": "success",
            "digest": full_digest,
            "total_tweets": len(recent),
            "quality_tweets": len(quality),
            "time_range": f"{cutoff.strftime('%Y-%m-%d %H:%M')} to now"
        })
        
    except Exception as e:
        import traceback
        return jsonify({
            "status": "error",
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@app.route('/api/generate_newsflow_digest')
def generate_newsflow_digest():
    """Generate AI-powered 24-hour NewsFlow intelligence digest"""
    try:
        from datetime import datetime, timezone, timedelta
        from anthropic import Anthropic
        import re

        def smart_parse_date(date_str):
            """Parse dates with or without microseconds"""
            if pd.isna(date_str):
                return None
            date_str = str(date_str)
            try:
                if '.' in date_str:
                    return pd.to_datetime(date_str, format='%Y-%m-%dT%H:%M:%S.%f')
                else:
                    return pd.to_datetime(date_str, format='%Y-%m-%dT%H:%M:%S')
            except:
                try:
                    return pd.to_datetime(date_str)
                except:
                    return None
        
        
        # Get NewsFlow items from last 24 hours
        # NewsFlow are email source_type with "- Story X" in title (split stories)
        import lancedb
        db = lancedb.connect('/mnt/lancedb_clean')
        table = db.open_table('unified_feed')
        df = table.to_pandas()
        
        # Filter for NewsFlow stories (MATCH FRONTEND FILTER)
        # Frontend shows: source_type='email' AND sender_tag contains 'Newsbrief'
        newsflow_df = df[(df['source_type'] == 'email') & 
                        (df['sender_tag'].str.contains('Newsbrief', case=False, na=False))].copy()
        
        # Use smart parsing for dates with/without microseconds
        newsflow_df['created_dt'] = newsflow_df['created_at'].apply(smart_parse_date)
        newsflow_df['created_dt'] = pd.to_datetime(newsflow_df['created_dt'], utc=True)
        
        # DEBUG: Check date range
        print(f"DEBUG NewsFlow: {len(newsflow_df)} total")
        if len(newsflow_df) > 0:
            print(f"DEBUG Most recent: {newsflow_df['created_dt'].max()}")
        
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        print(f"DEBUG Cutoff: {cutoff}")
        
        recent = newsflow_df[newsflow_df['created_dt'] > cutoff]
        print(f"DEBUG Recent: {len(recent)}")
        
        # Load junked IDs and filter
        junk_ids = _load_junk_ids()
        recent_no_junk = recent[~recent['id'].isin(junk_ids)]
        
        # Filter for quality (score > 4 for news)
        quality = recent_no_junk[recent_no_junk['ai_score'] > 4.0]
        quality = quality.sort_values('ai_score', ascending=False)
        
        if len(quality) == 0:
            return jsonify({
                "status": "success",
                "digest": "<h2>No NewsFlow stories in last 24 hours</h2>",
                "count": 0
            })
        
        # Prepare story summaries for Claude (top 100)
        story_summaries = []
        for _, story in quality.head(100).iterrows():
            source = story.get('sender', 'Unknown')
            title = story.get('title', story.get('subject', ''))
            content = story.get('content_text', '')[:500]
            themes = story.get('themes', '')
            score = story.get('ai_score', 0)
            
            # Remove "- Story X" suffix for cleaner presentation
            clean_title = re.sub(r' - Story \d+$', '', title, flags=re.IGNORECASE)
            
            story_summaries.append({
                "source": source,
                "title": clean_title,
                "content": content,
                "themes": themes,
                "score": score
            })
        
        # Group by source for diversity
        sources = {}
        for s in story_summaries:
            src = s['source']
            if src not in sources:
                sources[src] = []
            sources[src].append(s)
        
        # Build prompt for Claude
        stories_text = "\n\n".join([
            f"[{i+1}] {s['source']}: {s['title']}\n{s['content']}\nThemes: {s['themes']}"
            for i, s in enumerate(story_summaries)
        ])
        
        source_breakdown = ", ".join([f"{src} ({len(items)})" for src, items in list(sources.items())[:10]])
        
        prompt = f"""You are an elite intelligence analyst. Analyze these {len(quality)} news stories from the last 24 hours.

NEWS STORIES ({len(quality)} stories from {len(sources)} sources):
Sources: {source_breakdown}

{stories_text}

Create a COMPREHENSIVE HTML intelligence digest:

<h3 style="color: #ff6600;">1. MAJOR NEWS THEMES</h3>
<div style="background: #fef5e7; padding: 15px; border-radius: 5px;">
Identify 4-6 major themes with analysis. Explain why each matters and cite sources.
</div>

<h3 style="color: #d32f2f;">2. KEY DEVELOPMENTS</h3>  
<div style="background: #ffebee; padding: 15px; border-radius: 5px;">
Breaking news and market-moving stories with implications.
</div>

<h3 style="color: #1976d2;">3. REGIONAL FOCUS</h3>
<div style="background: #e3f2fd; padding: 15px; border-radius: 5px;">
US, China, Europe, EM breakdown with specific news.
</div>

<h3 style="color: #388e3c;">4. MARKET IMPLICATIONS</h3>
<div style="background: #e8f5e9; padding: 15px; border-radius: 5px;">
Equities, bonds, commodities, FX impacts from today's news.
</div>

<h3 style="color: #7b1fa2;">5. UNDER THE RADAR</h3>
<div style="background: #f3e5f5; padding: 15px; border-radius: 5px;">
Important but overlooked stories and second-order effects.
</div>

<h3 style="color: #00796b;">6. STRATEGIC SYNTHESIS</h3>
<div style="background: #e0f2f1; padding: 15px; border-radius: 5px;">
Connect the dots: What's the big picture? Key tensions and opportunities.
</div>

<h3 style="color: #ff5722;">7. ACTION ITEMS</h3>
<div style="background: #fbe9e7; padding: 15px; border-radius: 5px;">
1. Monitor: [specific indicators]
2. Position: [tactical moves]  
3. Hedge: [risk protection]
4. Research: [deep dive topics]
</div>

<div style="background: #f5f5f5; padding: 15px; border: 2px solid #ff6600; margin-top: 20px;">
<h4 style="color: #ff6600;">BOTTOM LINE</h4>
Executive summary of key takeaways and actionable intelligence.
</div>

CRITICAL: Provide DEEP ANALYSIS. Connect dots between stories. Quantify with data. 
Cite sources: <em style="color: #ff6600;">SourceName - "quote"</em>
Aim for 2000+ words of rich intelligence.
Return ONLY HTML."""

        # Call Claude
        api_key = "YOUR_API_KEY_HERE"
        client = Anthropic(api_key=api_key)
        
        response = client.messages.create(
            model="claude-3-7-sonnet-20250219",
            max_tokens=8000,
            temperature=0.3,
            messages=[{"role": "user", "content": prompt}]
        )
        
        digest_html = response.content[0].text if response.content else "Error"
        
        # Add header
        header = f"""
        <div style="background: linear-gradient(135deg, #ff6600 0%, #ff8800 100%); color: white; padding: 20px; border-radius: 8px; margin-bottom: 20px;">
            <h1 style="margin: 0 0 10px 0; color: white;">📰 NewsFlow Intelligence Digest</h1>
            <p style="margin: 5px 0; opacity: 0.9;">Last 24 Hours: {cutoff.strftime('%b %d, %H:%M UTC')} → Now</p>
            <p style="margin: 5px 0; opacity: 0.9;">
                📊 {len(recent):,} total stories | 
                ⭐ {len(quality)} quality stories | 
                🗑️ {len(recent) - len(quality)} filtered
            </p>
            <p style="margin: 5px 0; opacity: 0.9; font-size: 13px;">
                Sources: {', '.join(list(sources.keys())[:8])}
            </p>
        </div>
        """
        
        full_digest = header + digest_html
        
        return jsonify({
            "status": "success",
            "digest": full_digest,
            "total_stories": len(recent),
            "quality_stories": len(quality)
        })
        
    except Exception as e:
        import traceback
        return jsonify({
            "status": "error",
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8546, debug=False)
