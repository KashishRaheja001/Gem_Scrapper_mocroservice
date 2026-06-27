from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
import redis
from celery_app import REDIS_URL
from tasks import run_scrape_job

app = FastAPI(title="GeM Scraper Microservice", version="2.0.0")
redis_client = redis.from_url(REDIS_URL, decode_responses=True)

class ScrapeRequest(BaseModel):
    max_bids: int = 50
    search: str = ""
    delay: float = 0.5
    search_type: str = "fullText"
    status: str = "ongoing_bids"
    bid_type: str = "all"
    sort: str = "Bid-Start-Date-Latest"
    end_date_from: str = ""
    end_date_to: str = ""
    stop_threshold: int = 5

@app.post("/api/scrape")
def trigger_scrape(req: ScrapeRequest):
    task = run_scrape_job.delay(
        max_bids=req.max_bids, 
        search=req.search, 
        delay=req.delay,
        search_type=req.search_type,
        status=req.status,
        bid_type=req.bid_type,
        sort=req.sort,
        end_date_from=req.end_date_from,
        end_date_to=req.end_date_to,
        stop_threshold=req.stop_threshold
    )
    return {"message": "Scrape job queued", "task_id": task.id}

@app.get("/api/logs")
def get_recent_logs():
    try:
        logs = redis_client.lrange("gem:recent_logs", 0, 50)
        return {"logs": logs}
    except Exception:
        return {"logs": ["Error connecting to Redis"]}

@app.get("/admin", response_class=HTMLResponse)
def get_admin_panel():
    try:
        total_scraped = redis_client.scard("gem:scraped_bids") or 0
    except Exception:
        total_scraped = "Error connecting to Redis"

    html = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Advanced Scraper Admin Panel</title>
        <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
        <style>
            .terminal {{ background: #1e1e1e; color: #00ff00; font-family: monospace; padding: 15px; border-radius: 5px; height: 300px; overflow-y: auto; }}
        </style>
    </head>
    <body class="bg-light">
        <div class="container mt-4">
            <h2 class="mb-4 text-primary">⚙️ Advanced Scraper Dashboard</h2>
            
            <div class="row">
                <div class="col-md-6">
                    <div class="card shadow-sm mb-4">
                        <div class="card-body">
                            <h5 class="card-title text-success">System Status</h5>
                            <p class="card-text">Total Unique Tenders Hashed: <strong class="fs-4">{total_scraped}</strong></p>
                        </div>
                    </div>

                    <div class="card shadow-sm">
                        <div class="card-body">
                            <h5 class="card-title mb-3">Trigger Manual Scrape</h5>
                            <form action="/admin/start" method="post">
                                <div class="row">
                                    <div class="col-4 mb-3">
                                        <label class="form-label">Max Bids</label>
                                        <input type="number" class="form-control" name="max_bids" value="50">
                                    </div>
                                    <div class="col-4 mb-3">
                                        <label class="form-label">Delay (Sec)</label>
                                        <input type="number" step="0.1" class="form-control" name="delay" value="0.5">
                                    </div>
                                    <div class="col-4 mb-3">
                                        <label class="form-label">Stop Threshold</label>
                                        <input type="number" class="form-control" name="stop_threshold" value="5">
                                    </div>
                                </div>
                                <div class="mb-3">
                                    <label class="form-label">Search Keyword</label>
                                    <input type="text" class="form-control" name="search" placeholder="Leave empty for all">
                                </div>
                                <div class="row">
                                    <div class="col-6 mb-3">
                                        <label class="form-label">Search Type</label>
                                        <select class="form-select" name="search_type">
                                            <option value="fullText">Full Text</option>
                                            <option value="exact">Exact Match</option>
                                        </select>
                                    </div>
                                    <div class="col-6 mb-3">
                                        <label class="form-label">Status</label>
                                        <select class="form-select" name="status">
                                            <option value="ongoing_bids">Ongoing</option>
                                            <option value="bidrastatus">Bid/RA Status</option>
                                        </select>
                                    </div>
                                </div>
                                <div class="row">
                                    <div class="col-6 mb-3">
                                        <label class="form-label">Sort By</label>
                                        <select class="form-select" name="sort">
                                            <option value="Bid-Start-Date-Latest">Start Date (Latest)</option>
                                            <option value="Bid-End-Date-Latest">End Date (Latest)</option>
                                            <option value="Bid-Start-Date-Oldest">Start Date (Oldest)</option>
                                        </select>
                                    </div>
                                    <div class="col-6 mb-3">
                                        <label class="form-label">Bid Type</label>
                                        <select class="form-select" name="bid_type">
                                            <option value="all">All</option>
                                            <option value="services">Services</option>
                                            <option value="products">Products</option>
                                        </select>
                                    </div>
                                </div>
                                <div class="row">
                                    <div class="col-6 mb-3">
                                        <label class="form-label">End Date From</label>
                                        <input type="text" class="form-control" name="end_date_from" placeholder="DD-MM-YYYY">
                                    </div>
                                    <div class="col-6 mb-3">
                                        <label class="form-label">End Date To</label>
                                        <input type="text" class="form-control" name="end_date_to" placeholder="DD-MM-YYYY">
                                    </div>
                                </div>
                                <button type="submit" class="btn btn-success w-100 fw-bold">🚀 Start Scrape Job</button>
                            </form>
                        </div>
                    </div>
                </div>

                <div class="col-md-6">
                    <div class="card shadow-sm h-100">
                        <div class="card-body d-flex flex-column">
                            <h5 class="card-title">Live Scraper Logs</h5>
                            <div class="terminal flex-grow-1" id="logBox">
                                Loading logs...
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
        
        <script>
            function fetchLogs() {{
                fetch('/api/logs')
                    .then(response => response.json())
                    .then(data => {{
                        const logBox = document.getElementById('logBox');
                        logBox.innerHTML = data.logs.map(log => `<div>> ${{log}}</div>`).join('');
                    }});
            }}
            setInterval(fetchLogs, 2000);
            fetchLogs();
        </script>
    </body>
    </html>
    """
    return html

@app.post("/admin/start")
def admin_start(
    max_bids: int = Form(50), 
    delay: float = Form(0.5), 
    search: str = Form(""),
    search_type: str = Form("fullText"),
    status: str = Form("ongoing_bids"),
    sort: str = Form("Bid-Start-Date-Latest"),
    bid_type: str = Form("all"),
    end_date_from: str = Form(""),
    end_date_to: str = Form(""),
    stop_threshold: int = Form(5)
):
    run_scrape_job.delay(
        max_bids=max_bids, 
        search=search, 
        delay=delay,
        search_type=search_type,
        status=status,
        sort=sort,
        bid_type=bid_type,
        end_date_from=end_date_from,
        end_date_to=end_date_to,
        stop_threshold=stop_threshold
    )
    return RedirectResponse(url="/admin", status_code=303)
