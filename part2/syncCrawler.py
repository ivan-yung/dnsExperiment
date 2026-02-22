import csv
import os
import re
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

# --- Configuration ---
CSV_FILE_NAME = 'top-1m.csv' 
HAR_DIR = './top100_harfiles'
MAX_SUCCESSFUL_CRAWLS = 100

# The "Sweetspot" Settings:
# 1. How long to wait for the initial page document
PAGE_LOAD_TIMEOUT = 5000  # 5 seconds
# 2. How long to wait *after* success to capture trackers/ads
ADDITIONAL_WAIT = 3000  # 3 seconds
# ---------------------

def get_sites_from_csv(filename):
    """Reads a list of sites from the second column (Column B) of a CSV file."""
    sites = []
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            for i, row in enumerate(reader):
                if row and len(row) > 1:
                    site = row[1].strip()
                    if site:
                        sites.append(site)
                elif row:
                    print(f"Warning: Skipping row {i+1} in CSV. Expected data in 2nd column, but found: {row}")
    except FileNotFoundError:
        print(f"Error: CSV file '{filename}' not found.")
        print("Please create this file with an index in column A and a domain in column B.")
        return None
    except Exception as e:
        print(f"Error reading CSV file: {e}")
        return None
    
    if not sites:
        print("Warning: No sites were loaded from the CSV. Ensure column B contains domains.")
        
    return sites

def create_safe_filename(url):
    """Creates a filesystem-safe filename from a URL's domain."""
    domain = urlparse(url).netloc
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', domain)
    return f"{safe_name}.har"

def main():
    """Main function to run the crawl."""
    
    sites = get_sites_from_csv(CSV_FILE_NAME)
    if not sites:
        print("No sites to crawl. Exiting.")
        return

    print(f"Found {len(sites)} sites to crawl. Starting...")
    print(f"Will stop after {MAX_SUCCESSFUL_CRAWLS} successful crawls.")
    print(f"Settings: {PAGE_LOAD_TIMEOUT / 1000}s page timeout + {ADDITIONAL_WAIT / 1000}s extra wait.")

    os.makedirs(HAR_DIR, exist_ok=True)
    
    successful_crawls = 0

    with sync_playwright() as p:
        browser = p.chromium.launch()

        for i, site in enumerate(sites):
            if successful_crawls >= MAX_SUCCESSFUL_CRAWLS:
                print(f"\nReached target of {MAX_SUCCESSFUL_CRAWLS} successful crawls. Stopping.")
                break

            context = None
            url = site
            success = False # Flag to track if this site was successful
            
            if not url.startswith('http'):
                url = f'https://{url}'

            har_filename = create_safe_filename(url)
            har_path = os.path.join(HAR_DIR, har_filename)
            
            print(f"\n--- Attempting ({successful_crawls + 1}/{MAX_SUCCESSFUL_CRAWLS}) | Site {i + 1}/{len(sites)}: {url} ---")

            try:
                context = browser.new_context(
                    record_har_path=har_path,
                    ignore_https_errors=True
                )
                
                page = context.new_page()
                
                # 1. Navigate to the page
                page.goto(url, wait_until='domcontentloaded', timeout=PAGE_LOAD_TIMEOUT)
                
                # 2. ** NEW ** Wait for extra time to capture trackers
                print(f"  [SUCCESS] Page loaded. Waiting {ADDITIONAL_WAIT / 1000}s for trackers...")
                page.wait_for_timeout(ADDITIONAL_WAIT)
                
                # If we reach this line, navigation was successful
                print(f"  [CAPTURED] Successfully crawled: {url}")
                successful_crawls += 1
                success = True # Mark as successful

            except PlaywrightTimeoutError:
                print(f"  [FAILED]  TimeoutError: {url} failed to load within {PAGE_LOAD_TIMEOUT / 1000}s.")
            except Exception as e:
                print(f"  [FAILED]  An error occurred with {url}: {type(e).__name__}")
                print(f"            Details: {str(e)[:100]}...")
            finally:
                if context:
                    context.close()
                
                if success:
                    print(f"  [SAVED]   HAR file: {har_path}")
                elif os.path.exists(har_path):
                    try:
                        os.remove(har_path)
                        print(f"  [DELETED] Unsuccessful HAR: {har_path}")
                    except OSError as e:
                        print(f"  [ERROR]   Could not delete unsuccessful HAR: {e}")

        browser.close()

    print("\n" + "="*30)
    print("Crawl Complete")
    print(f"Successfully collected: {successful_crawls} / {MAX_SUCCESSFUL_CRAWLS} HAR files.")
    print(f"Total sites processed: {i+1} / {len(sites)}.")
    print(f"HAR files are saved in: {os.path.abspath(HAR_DIR)}")
    print("="*30)

if __name__ == "__main__":
    main()