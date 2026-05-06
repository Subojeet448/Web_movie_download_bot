from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
import httpx
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, quote_plus
import urllib.robotparser
import re

app = FastAPI(
    title="🎬 Movie Scraper API",
    description="Kisi bhi website pe movie search karo — robots.txt check ke saath",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


# ══════════════════════════════════════════════
# HELPER: robots.txt check
# ══════════════════════════════════════════════
def is_bot_allowed(base_url: str, path: str = "/") -> bool:
    try:
        rp = urllib.robotparser.RobotFileParser()
        robots_url = base_url.rstrip("/") + "/robots.txt"
        rp.set_url(robots_url)
        rp.read()
        return rp.can_fetch("*", urljoin(base_url, path))
    except Exception:
        return True  # robots.txt nahi mila = allowed


# ══════════════════════════════════════════════
# HELPER: Movie page se download links nikalo
# ══════════════════════════════════════════════
def extract_download_links(soup: BeautifulSoup, page_url: str) -> list[dict]:
    links = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(strip=True)
        text_lower = text.lower()
        if any(kw in text_lower for kw in [
            "download", "480p", "720p", "1080p", "4k", "hdrip",
            "bluray", "blu-ray", "web-dl", "webrip", "dvdrip", "direct link"
        ]):
            full = href if href.startswith("http") else urljoin(page_url, href)
            if full not in seen:
                seen.add(full)
                links.append({"label": text or "Download", "url": full})
        if len(links) >= 10:
            break
    return links


# ══════════════════════════════════════════════
# HELPER: Website scraper
# ══════════════════════════════════════════════
def scrape_movies(base_url: str, movie_name: str) -> list[dict]:
    encoded = quote_plus(movie_name)
    parsed = urlparse(base_url)
    base = f"{parsed.scheme}://{parsed.netloc}"

    search_patterns = [
        f"{base}/?s={encoded}",
        f"{base}/search?q={encoded}",
        f"{base}/search/{encoded}/",
        f"{base}/?search={encoded}",
        f"{base}/movies/?s={encoded}",
        f"{base}/?query={encoded}",
        f"{base}/find?q={encoded}",
        f"{base}/search?keyword={encoded}",
    ]

    results = []

    for search_url in search_patterns:
        try:
            with httpx.Client(timeout=12, follow_redirects=True) as client:
                resp = client.get(search_url, headers=HEADERS)
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")

            # Multiple selector strategies
            candidates = (
                soup.select("article") or
                soup.select(".post") or
                soup.select(".movie-item") or
                soup.select(".item") or
                soup.select(".result-item") or
                soup.select(".card") or
                soup.select(".entry") or
                soup.select("li.result") or
                soup.select(".tray-item") or
                soup.select("div[class*='movie']") or
                soup.select("div[class*='film']")
            )

            keywords = [w.lower() for w in movie_name.split() if len(w) > 2]

            for card in candidates[:20]:
                title_tag = (
                    card.find("h2") or
                    card.find("h3") or
                    card.find("h1") or
                    card.find(class_=re.compile(r"title|name", re.I)) or
                    card.find("a")
                )
                if not title_tag:
                    continue

                title_text = title_tag.get_text(strip=True)
                if not title_text:
                    continue

                # Match check
                if not any(kw in title_text.lower() for kw in keywords):
                    continue

                link_tag = card.find("a", href=True)
                movie_url = urljoin(base, link_tag["href"]) if link_tag else ""

                img_tag = card.find("img")
                thumbnail = ""
                if img_tag:
                    thumbnail = (
                        img_tag.get("src") or
                        img_tag.get("data-src") or
                        img_tag.get("data-lazy-src") or ""
                    )
                    if thumbnail and not thumbnail.startswith("http"):
                        thumbnail = urljoin(base, thumbnail)

                desc_tag = card.find("p") or card.find(class_=re.compile(r"desc|excerpt|summary|content", re.I))
                description = desc_tag.get_text(strip=True)[:250] if desc_tag else ""

                # Year / rating
                year_match = re.search(r"\b(19|20)\d{2}\b", card.get_text())
                year = year_match.group() if year_match else ""

                results.append({
                    "title": title_text,
                    "year": year,
                    "page_url": movie_url,
                    "thumbnail": thumbnail,
                    "description": description,
                    "download_links": [],
                    "available_qualities": []
                })

                if len(results) >= 10:
                    break

            if results:
                break

        except Exception:
            continue

    # ── Detail pages pe ja kar download links dhundo ──
    for item in results:
        if not item["page_url"]:
            continue
        try:
            with httpx.Client(timeout=12, follow_redirects=True) as client:
                resp = client.get(item["page_url"], headers=HEADERS)
            if resp.status_code != 200:
                continue

            detail_soup = BeautifulSoup(resp.text, "html.parser")
            item["download_links"] = extract_download_links(detail_soup, item["page_url"])

            # Quality tags
            qualities = re.findall(
                r"\b(480p|720p|1080p|2160p|4K|HDRip|BluRay|WEB-DL|WEBRip|DVDRip|HDCAM)\b",
                resp.text, re.I
            )
            item["available_qualities"] = list(dict.fromkeys(q.upper() for q in qualities))[:8]

            # Extra meta: size, language
            size_match = re.search(r"(\d+(?:\.\d+)?\s*(?:MB|GB))", resp.text, re.I)
            item["file_size"] = size_match.group() if size_match else ""

            lang_match = re.search(r"(?:Language|Lang)[:\s]+([A-Za-z\s,/]+)", resp.text, re.I)
            item["language"] = lang_match.group(1).strip()[:40] if lang_match else ""

        except Exception:
            pass

    return results


# ══════════════════════════════════════════════
# ROOT — HTML Landing Page
# ══════════════════════════════════════════════
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def root():
    return """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>🎬 Movie Scraper API</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:'Segoe UI',sans-serif;background:#0f0f0f;color:#eee;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:20px}
  .card{background:#1a1a2e;border:1px solid #e94560;border-radius:16px;padding:40px;max-width:700px;width:100%;box-shadow:0 0 40px #e9456022}
  h1{font-size:2rem;color:#e94560;margin-bottom:8px}
  p{color:#aaa;margin-bottom:24px;line-height:1.6}
  .endpoint{background:#16213e;border-radius:10px;padding:16px;margin-bottom:14px;border-left:3px solid #e94560}
  .endpoint code{color:#e94560;font-size:0.9rem;display:block;margin-bottom:6px;word-break:break-all}
  .endpoint small{color:#888}
  .badge{display:inline-block;padding:2px 10px;border-radius:20px;font-size:0.75rem;font-weight:bold;margin-right:6px}
  .get{background:#0d7f3f;color:#fff}
  a{color:#e94560;text-decoration:none}
  a:hover{text-decoration:underline}
  .tag{background:#e9456022;color:#e94560;padding:4px 10px;border-radius:6px;font-size:0.8rem;margin-right:6px}
</style>
</head>
<body>
<div class="card">
  <h1>🎬 Movie Scraper API</h1>
  <p>Kisi bhi website pe movie search karo. Bot allowed hai ya nahi check karta hai, phir movie dhundh ke download links deta hai.</p>

  <div class="endpoint">
    <code><span class="badge get">GET</span>/search?website=URL&amp;movie=NAAM</code>
    <small>Movie search karo — robots.txt check + download links + details</small>
  </div>

  <div class="endpoint">
    <code><span class="badge get">GET</span>/robots-check?website=URL</code>
    <small>Sirf check karo ki bot allowed hai ya nahi</small>
  </div>

  <div class="endpoint">
    <code><span class="badge get">GET</span>/docs</code>
    <small>📄 Swagger UI — interactive API docs</small>
  </div>

  <br/>
  <p style="font-size:0.85rem">
    <strong>Example:</strong><br/>
    <a href="/search?website=https://archive.org&movie=inception" target="_blank">
      /search?website=https://archive.org&amp;movie=inception
    </a>
  </p>
  <br/>
  <div>
    <span class="tag">FastAPI</span>
    <span class="tag">BeautifulSoup4</span>
    <span class="tag">Vercel</span>
    <span class="tag">Python 3.11</span>
  </div>
</div>
</body>
</html>
"""


# ══════════════════════════════════════════════
# /search — Main Endpoint
# ══════════════════════════════════════════════
@app.get("/search", summary="🎬 Movie Search Karo")
async def search_movie(
    website: str = Query(..., description="Website URL (e.g. https://archive.org)"),
    movie: str = Query(..., description="Movie ka naam (e.g. Pathaan)")
):
    """
    ## Kaam kaise karta hai:
    1. **robots.txt** check karta hai — bot allowed hai ya nahi
    2. Allowed hai to website pe **movie search** karta hai
    3. **Top 10 results** return karta hai download links ke saath

    ### Status Types:
    - `success` → Movie mili, results ready
    - `not_found` → Movie nahi mili
    - `not_allowed` → robots.txt ne block kiya
    - `error` → Kuch aur gadbad
    """
    # Normalize URL
    if not website.startswith("http"):
        website = "https://" + website
    parsed = urlparse(website)
    if not parsed.netloc:
        return JSONResponse(status_code=400, content={
            "status": "error",
            "message": "❌ Valid website URL do (e.g. https://example.com)"
        })

    base_url = f"{parsed.scheme}://{parsed.netloc}"

    # Step 1: robots.txt check
    allowed = is_bot_allowed(base_url)
    if not allowed:
        return JSONResponse(status_code=403, content={
            "status": "not_allowed",
            "message": f"❌ Bot allowed nahi hai '{parsed.netloc}' pe. robots.txt ne block kiya.",
            "website": base_url,
            "movie": movie
        })

    # Step 2: Scrape
    try:
        results = scrape_movies(base_url, movie)
    except Exception as e:
        return JSONResponse(status_code=500, content={
            "status": "error",
            "message": f"Scraping error: {str(e)}",
            "website": base_url,
            "movie": movie
        })

    # Step 3: Return
    if not results:
        return JSONResponse(status_code=404, content={
            "status": "not_found",
            "message": f"🔍 '{movie}' nahi mili '{parsed.netloc}' pe.",
            "website": base_url,
            "movie": movie
        })

    return JSONResponse(status_code=200, content={
        "status": "success",
        "message": f"✅ {len(results)} result(s) mile",
        "website": base_url,
        "movie": movie,
        "total_results": len(results),
        "results": results
    })


# ══════════════════════════════════════════════
# /robots-check
# ══════════════════════════════════════════════
@app.get("/robots-check", summary="🤖 robots.txt Check Karo")
async def check_robots(
    website: str = Query(..., description="Website URL")
):
    """Sirf check karo ki is website pe bot allowed hai ya nahi"""
    if not website.startswith("http"):
        website = "https://" + website
    parsed = urlparse(website)
    base_url = f"{parsed.scheme}://{parsed.netloc}"
    allowed = is_bot_allowed(base_url)
    return {
        "website": base_url,
        "bot_allowed": allowed,
        "status": "allowed" if allowed else "not_allowed",
        "message": "✅ Bot allowed hai" if allowed else "❌ Bot blocked hai (robots.txt)"
    }
