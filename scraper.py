import json
import re
import time
import os
import redis
import requests
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from urllib.parse import urlencode, urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

from celery_app import REDIS_URL

BASE_URL = "https://bidplus.gem.gov.in"
LIST_URL = f"{BASE_URL}/all-bids"
DATA_URL = f"{BASE_URL}/all-bids-data"

redis_client = redis.from_url(REDIS_URL)

def log_to_redis(message: str):
    timestamp = datetime.now().strftime("%H:%M:%S")
    formatted = f"[{timestamp}] {message}"
    print(formatted)
    redis_client.lpush("gem:recent_logs", formatted)
    redis_client.ltrim("gem:recent_logs", 0, 99)  # Keep only last 100 logs

def first(value, default=""):
    if isinstance(value, list):
        return value[0] if value else default
    return default if value is None else value

def clean(value):
    value = first(value)
    if value is None:
        return ""
    return str(value).strip()

def format_datetime(value):
    raw = clean(value)
    if not raw:
        return ""
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    return parsed.astimezone(timezone.utc).strftime("%d-%m-%Y %I:%M %p UTC")

def extract_csrf(html):
    patterns = [
        r"csrf_bd_gem_nk'\s*:\s*'([^']+)'",
        r'"csrf_bd_gem_nk"\s*:\s*"([^"]+)"',
        r'name=["\']csrf_bd_gem_nk["\']\s+value=["\']([^"\']+)["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, html)
        if match:
            return match.group(1)
    raise RuntimeError("Could not find csrf_bd_gem_nk token on GeM all-bids page.")

def document_path(doc):
    bid_id = clean(doc.get("b_id"))
    bid_type = clean(doc.get("b_bid_type"))
    eval_type = clean(doc.get("b_eval_type"))

    if bid_type == "5":
        route = "showdirectradocumentPdf"
    elif bid_type == "2":
        route = "list-ra-schedules" if eval_type and eval_type != "0" else "showradocumentPdf"
    else:
        route = "showbidDocument"

    return urljoin(BASE_URL, f"/{route}/{bid_id}") if bid_id else ""

def normalize_bid(doc, scraped_at="", source_page="", request_delay_seconds=""):
    bid_id = clean(doc.get("b_id"))
    return {
        "bid_id": bid_id,
        "bid_number": clean(doc.get("b_bid_number")),
        "bid_type": clean(doc.get("b_bid_type")),
        "category": clean(doc.get("b_category_name")),
        "quantity": clean(doc.get("b_total_quantity")),
        "start_date": format_datetime(doc.get("final_start_date_sort")),
        "end_date": format_datetime(doc.get("final_end_date_sort")),
        "ministry": clean(doc.get("ba_official_details_minName")),
        "department": clean(doc.get("ba_official_details_deptName")),
        "is_high_value": first(doc.get("is_high_value"), False),
        "is_global_tender": clean(doc.get("ba_is_global_tendering")),
        "is_rate_contract": clean(doc.get("is_rc_bid")),
        "parent_bid_id": clean(doc.get("b_id_parent")),
        "parent_bid_number": clean(doc.get("b_bid_number_parent")),
        "document_url": document_path(doc),
        "source_url": LIST_URL,
        "source_page": source_page,
        "scraped_at_utc": scraped_at,
        "request_delay_seconds": request_delay_seconds,
    }

class GemBidScraper:
    def __init__(self, delay=0.5):
        self.delay = delay
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self.csrf_token = ""

    def request(self, url, data=None, extra_headers=None):
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0 Safari/537.36"
            ),
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": BASE_URL,
            "Referer": LIST_URL,
        }
        if extra_headers:
            headers.update(extra_headers)

        encoded_data = None
        if data is not None:
            encoded_data = urlencode(data).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            headers["X-Requested-With"] = "XMLHttpRequest"

        request = Request(url, data=encoded_data, headers=headers)
        with self.opener.open(request, timeout=45) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(charset, errors="replace")

    def start(self):
        log_to_redis("Initiating GeM Session and fetching CSRF token...")
        html = self.request(
            LIST_URL,
            extra_headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
        )
        self.csrf_token = extract_csrf(html)
        log_to_redis(f"Session established. Token: {self.csrf_token[:5]}...")

    def fetch_page(self, page=None, search="", search_type="fullText", bid_status_type="ongoing_bids", bid_type="all", sort="Bid-Start-Date-Latest", end_date_from="", end_date_to=""):
        if not self.csrf_token:
            self.start()

        payload = {
            "param": {"searchBid": search, "searchType": search_type},
            "filter": {
                "bidStatusType": bid_status_type,
                "byType": bid_type,
                "highBidValue": "",
                "byEndDate": {"from": end_date_from, "to": end_date_to},
                "sort": sort,
            },
        }
        if page is not None:
            payload["page"] = page

        body = {
            "payload": json.dumps(payload, separators=(",", ":")),
            "csrf_bd_gem_nk": self.csrf_token,
        }
        raw = self.request(DATA_URL, data=body)
        data = json.loads(raw)
        if data.get("code") != 200:
            log_to_redis(f"ERROR: GeM returned unexpected response: {data}")
            raise RuntimeError(f"GeM returned unexpected response: {data}")
        return data["response"]["response"]

    def scrape(self, max_bids=50, stop_threshold=5, **filters):
        bids = []
        page = 1
        total_found = None
        scraped_at = datetime.now(timezone.utc).isoformat()
        
        main_service_webhook = os.getenv("MAIN_SERVICE_WEBHOOK", "http://main-service:8001/api/ingest")
        log_to_redis(f"Started Scrape Job (Max: {max_bids}, StopThreshold: {stop_threshold}, Search: '{filters.get('search', '')}')")

        # Generate a unique key based on the current search filters
        filter_str = f"{filters.get('search', '')}_{filters.get('bid_status_type', '')}_{filters.get('bid_type', '')}"
        last_seen_key = f"gem:last_seen:{filter_str}"
        
        # Load the last seen bids from the previous run
        last_seen_bids = set(redis_client.lrange(last_seen_key, 0, -1))
        current_run_top_bids = []
        duplicate_count = 0
        stop_job = False

        while len(bids) < max_bids and not stop_job:
            log_to_redis(f"Fetching page {page}...")
            response = self.fetch_page(page=page if page > 1 else None, **filters)
            docs = response.get("docs", [])
            total_found = response.get("numFound", total_found)
            
            if not docs:
                log_to_redis("No more documents found on page.")
                break

            for doc in docs:
                bid_data = normalize_bid(doc, scraped_at, page, self.delay)
                bid_id = bid_data["bid_id"]
                
                # Save the first 50 bids of THIS run to become the check for the NEXT run
                if len(current_run_top_bids) < 50:
                    current_run_top_bids.append(bid_id)

                # Chronological Stop Logic
                if bid_id in last_seen_bids:
                    duplicate_count += 1
                    log_to_redis(f"⏭️ [SEEN] {bid_data.get('bid_number')} (Duplicate {duplicate_count}/{stop_threshold})")
                    if duplicate_count >= stop_threshold:
                        log_to_redis(f"🛑 STOPPING: Encountered {stop_threshold} previously seen bids. Reached old data.")
                        stop_job = True
                        break
                    continue

                bids.append(bid_data)
                log_to_redis(f"✅ [NEW] {bid_data['bid_number']} - Sending to webhook")
                try:
                    # Forward to the future Main Service
                    requests.post(main_service_webhook, json=bid_data, timeout=5)
                except Exception as e:
                    pass # Ignore webhook failures for now until Main Service is up

                # Save locally for testing/debugging
                try:
                    os.makedirs("/app/data", exist_ok=True)
                    with open("/app/data/scraped_data.json", "a") as f:
                        f.write(json.dumps(bid_data) + "\n")
                except Exception as e:
                    print(f"Failed to write locally: {e}")

                if len(bids) >= max_bids:
                    break
                    
            if stop_job:
                break

            start = int(response.get("start", 0))
            if start + len(docs) >= int(total_found or 0):
                log_to_redis("Reached total found documents limit.")
                break

            page += 1
            time.sleep(self.delay)

        # Update the Redis list for the next run
        if current_run_top_bids:
            redis_client.delete(last_seen_key)
            redis_client.rpush(last_seen_key, *current_run_top_bids)

        log_to_redis(f"Job Complete! Extracted {len(bids)} completely new bids.")
        return bids, total_found
