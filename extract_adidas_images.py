#!/usr/bin/env python3
"""
extract_adidas_images.py

Usage examples:
  python extract_adidas_images.py --url "https://www.adidas.com/..." --club "FC Barcelona" --out images.csv
  python extract_adidas_images.py --urls-file urls.txt --club "FC Barcelona" --out images.csv

The output CSV will contain rows like:
"FC Barcelona","["https://.../img1.jpg","https://.../img2.jpg", ...]"

Dependencies:
  pip install selenium webdriver-manager

Notes:
 - The script uses a headless Chrome controlled by Selenium.
 - It tries to find images that mention the club name in src or alt text (case-insensitive).
 - If fewer than 4 are found, it will include other likely product images (no data: URIs / svgs).
 - Make sure your environment has Chrome installed. webdriver-manager will download a compatible driver.
 - Respect site terms of use and robots.txt. This script is for extraction/testing only.
"""

import argparse
import csv
import json
import re
import time
from urllib.parse import urljoin, urlparse

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from webdriver_manager.chrome import ChromeDriverManager

# Config
DEFAULT_WAIT_AFTER_LOAD = 2.0  # seconds to wait after page load for dynamic images
MAX_IMAGES = 4

# helpers
ASSET_RE = re.compile(r'https?://[^\s"\'<>]+')
SRCSET_SPLIT_RE = re.compile(r'\s*,\s*')
DATA_URI_PREFIX = ("data:", "blob:")

def normalize_url(base, url):
    if not url:
        return None
    url = url.strip()
    # ignore empty or JS pseudo URLs
    if url.lower().startswith(("javascript:", "#")):
        return None
    # relative -> join
    return urljoin(base, url)

def parse_srcset(srcset_value, base):
    if not srcset_value:
        return []
    parts = SRCSET_SPLIT_RE.split(srcset_value.strip())
    urls = []
    for p in parts:
        # each part like 'https://... 640w' or 'https://...' -> we want the url portion
        m = ASSET_RE.search(p)
        if m:
            url = normalize_url(base, m.group(0))
            if url:
                urls.append(url)
    return urls

def is_valid_image_url(u):
    if not u:
        return False
    low = u.lower()
    if any(low.startswith(p) for p in DATA_URI_PREFIX):
        return False
    # skip svg icons or very small inline icons that commonly contain '.svg' or '/icons/'
    if low.endswith('.svg') or '/icon' in low or '/icons/' in low:
        return False
    return True

def collect_images_from_page(driver, page_url, club_name):
    """
    Returns a list of unique image URLs (strings), ordered by appearance.
    Prefer images that include club_name in src/alt (case-insensitive).
    """
    base = page_url
    imgs = driver.find_elements(By.TAG_NAME, "img")
    collected = []
    seen = set()

    club_lower = (club_name or "").strip().lower()

    # Helper to try to add url
    def try_add(u):
        if not u:
            return False
        u = normalize_url(base, u)
        if not u or not is_valid_image_url(u):
            return False
        if u in seen:
            return False
        seen.add(u)
        collected.append(u)
        return True

    # 1) First pass: gather candidates that match club name in src or alt
    club_candidates = []
    generic_candidates = []
    for img in imgs:
        try:
            src = img.get_attribute("src")
            srcset = img.get_attribute("srcset")
            alt = img.get_attribute("alt") or ""
            # gather urls from src, srcset
            urls = []
            if src:
                urls.append(src)
            if srcset:
                urls.extend(parse_srcset(srcset, base))
            # classify
            matched_club = False
            for u in urls:
                u_norm = (u or "").lower()
                if club_lower and club_lower in u_norm:
                    matched_club = True
                    break
                if club_lower and club_lower in (alt or "").lower():
                    matched_club = True
                    break
            if matched_club:
                for u in urls:
                    if is_valid_image_url(u):
                        club_candidates.append(u)
            else:
                for u in urls:
                    if is_valid_image_url(u):
                        generic_candidates.append(u)
        except Exception:
            # ignore individual extraction errors
            continue

    # Add club candidates first (preserve order, unique)
    for u in club_candidates:
        if len(collected) >= MAX_IMAGES:
            break
        try_add(u)

    # If not enough, add generic candidates
    for u in generic_candidates:
        if len(collected) >= MAX_IMAGES:
            break
        try_add(u)

    # As a last resort, also look in page source for absolute URLs (this may find JSON blobs)
    if len(collected) < MAX_IMAGES:
        page_html = driver.page_source
        for m in ASSET_RE.finditer(page_html):
            if len(collected) >= MAX_IMAGES:
                break
            cand = normalize_url(base, m.group(0))
            if is_valid_image_url(cand):
                try_add(cand)

    return collected[:MAX_IMAGES]


def make_driver(headless=True):
    opts = Options()
    if headless:
        # use new headless mode if available
        opts.add_argument("--headless=new")
        opts.add_argument("--disable-gpu")
    # common options to be polite / stable
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    # reduce image load? we need images so keep default
    driver = webdriver.Chrome(ChromeDriverManager().install(), options=opts)
    driver.set_page_load_timeout(30)
    return driver


def process_single_url(driver, url, club, wait_after_load=DEFAULT_WAIT_AFTER_LOAD):
    try:
        driver.get(url)
    except Exception as e:
        # try to continue even if navigation had issues
        print(f"Warning: error loading {url!r}: {e}")
    # give the page a moment to load dynamic content
    time.sleep(wait_after_load)
    imgs = collect_images_from_page(driver, url, club)
    return imgs


def main():
    ap = argparse.ArgumentParser(description="Extract first 4 product images filtered by club name and append to CSV.")
    ap.add_argument("--url", help="Single product URL to process.")
    ap.add_argument("--urls-file", help="File with product URLs (one per line).")
    ap.add_argument("--club", required=True, help="Club name to filter images by (e.g. 'FC Barcelona').")
    ap.add_argument("--out", default="adidas_images.csv", help="Output CSV file (appends).")
    ap.add_argument("--headless", action="store_true", help="Run Chrome in headless mode (default behavior).")
    ap.add_argument("--wait", type=float, default=DEFAULT_WAIT_AFTER_LOAD, help="Seconds to wait after page load for dynamic images.")
    args = ap.parse_args()

    urls = []
    if args.url:
        urls.append(args.url.strip())
    if args.urls_file:
        with open(args.urls_file, "r", encoding="utf-8") as fh:
            for line in fh:
                line=line.strip()
                if line:
                    urls.append(line)

    if not urls:
        print("No URLs provided. Use --url or --urls-file.")
        return

    driver = make_driver(headless=args.headless)
    try:
        # open CSV for append
        with open(args.out, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
            for u in urls:
                print("Processing:", u)
                images = process_single_url(driver, u, args.club, wait_after_load=args.wait)
                # ensure images is a JSON list in CSV second column
                images_json = json.dumps(images, ensure_ascii=False)
                # Write row: club name, images json
                writer.writerow([args.club, images_json])
                print(" -> Found", len(images), "images.")
    finally:
        driver.quit()
    print("Done. Output appended to", args.out)


if __name__ == "__main__":
    main()
