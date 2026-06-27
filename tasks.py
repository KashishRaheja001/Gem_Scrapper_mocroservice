from celery_app import app
from scraper import GemBidScraper, log_to_redis

@app.task(bind=True, max_retries=3)
def run_scrape_job(self, max_bids=50, search="", search_type="fullText", status="ongoing_bids", bid_type="all", sort="Bid-Start-Date-Latest", end_date_from="", end_date_to="", delay=0.5, stop_threshold=5):
    """
    Celery background task that runs the scraper asynchronously.
    """
    try:
        scraper = GemBidScraper(delay=delay)
        bids, total = scraper.scrape(
            max_bids=max_bids,
            search=search,
            search_type=search_type,
            bid_status_type=status,
            bid_type=bid_type,
            sort=sort,
            end_date_from=end_date_from,
            end_date_to=end_date_to,
            stop_threshold=stop_threshold
        )
        return {"status": "success", "bids_scraped": len(bids), "total_found": total}
    except Exception as exc:
        error_msg = f"❌ Network Error or Failure: {exc}"
        print(error_msg)
        log_to_redis(error_msg)
        log_to_redis(f"⏳ Waiting 60 seconds before retrying (Attempt {self.request.retries + 1}/3)...")
        self.retry(exc=exc, countdown=60) # Retry after 1 minute if GeM is down
