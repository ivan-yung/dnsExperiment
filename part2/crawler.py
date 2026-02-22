# from playwright.sync_api import sync_playwright

# with sync_playwright() as p:
#     browser = p.chromium.launch()
#     context = browser.new_context(record_har_path="./top100_harfiles/nytimes.har", ignore_https_errors=True)

#     page = context.new_page()
#     page.goto("https://www.nytimes.com")

#     context.close()
#     browser.close()
    
    
import csv
import os
import re
import asyncio
from urllib.parse import urlparse
from playwright.async_api import async_playwright, Playwright, Browser
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

# --- Configuration ---
CSV_FILE_NAME = 'top-1m.csv' 
HAR_DIR = './top100_harfiles'
MAX_SUCCESSFUL_CRAWLS = 100

PAGE_LOAD_TIMEOUT = 5000  # 5 seconds
ADDITIONAL_WAIT = 3000  # 3 seconds

MAX_CONCURRENT_TASKS = 5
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

class CrawlState:
    """A helper class to safely manage state across async tasks."""
    def __init__(self, max_crawls):
        self.max_crawls = max_crawls
        self.successful_crawls = 0
        self.lock = asyncio.Lock()
        self.stop_event = asyncio.Event()
        self.all_tasks = [] # *** NEW: To hold references to all tasks ***

async def crawl_site(site: str, browser: Browser, semaphore: asyncio.Semaphore, state: CrawlState, total_sites: int):
    """
    The main async worker function to crawl a single site.
    """
    
    # Get a reference to the current task (self)
    current_task = asyncio.current_task()

    try:
        if state.stop_event.is_set():
            return

        async with semaphore:
            if state.stop_event.is_set():
                return
            
            context = None
            success_and_saved = False
            url = site
            
            if not url.startswith('http'):
                url = f'https://{url}'

            har_filename = create_safe_filename(url)
            har_path = os.path.join(HAR_DIR, har_filename)
            
            current_count = 0
            async with state.lock:
                current_count = state.successful_crawls + 1
            
            print(f"\n--- Attempting ({current_count}/{state.max_crawls}): {url} ---")

            try:
                context = await browser.new_context(
                    record_har_path=har_path,
                    ignore_https_errors=True
                )
                
                page = await context.new_page()
                
                await page.goto(url, wait_until='load', timeout=PAGE_LOAD_TIMEOUT)
                
                print(f"  [SUCCESS] Page loaded. Waiting {ADDITIONAL_WAIT / 1000}s for trackers... ({url})")
                await page.wait_for_timeout(ADDITIONAL_WAIT)
                
                async with state.lock:
                    if state.successful_crawls < state.max_crawls:
                        state.successful_crawls += 1
                        success_and_saved = True
                        print(f"  [CAPTURED] Successfully crawled: {url} ({state.successful_crawls}/{state.max_crawls})")
                        
                        if state.successful_crawls == state.max_crawls:
                            print("!!! HIT LIMIT: Setting stop event and cancelling other tasks. !!!")
                            state.stop_event.set()
                            
                            # *** NEW: Cancel all other running tasks ***
                            for task in state.all_tasks:
                                if task is not current_task and not task.done():
                                    task.cancel()
                    else:
                        print(f"  [SKIPPED] Success, but limit {state.max_crawls} already reached. ({url})")
                        success_and_saved = False

            except PlaywrightTimeoutError:
                print(f"  [FAILED]  TimeoutError: {url} failed to load within {PAGE_LOAD_TIMEOUT / 1000}s.")
            except Exception as e:
                if not state.stop_event.is_set():
                    print(f"  [FAILED]  An error occurred with {url}: {type(e).__name__}")
                    print(f"            Details: {str(e)[:100]}...")
            finally:
                if context:
                    await context.close()
                
                if not success_and_saved and os.path.exists(har_path):
                    try:
                        os.remove(har_path)
                        print(f"  [DELETED] Unsuccessful/Skipped HAR: {har_path}")
                    except OSError as e:
                        print(f"  [ERROR]   Could not delete unsuccessful HAR: {e}")

    except asyncio.CancelledError:
        # This is now expected!
        print(f"  [CANCELLED] Task for {site} was cancelled (limit reached).")


async def main():
    """Main async function to set up and run the crawl."""
    
    sites = get_sites_from_csv(CSV_FILE_NAME)
    if not sites:
        print("No sites to crawl. Exiting.")
        return

    print(f"Found {len(sites)} sites to crawl.")
    print(f"Starting parallel crawl with {MAX_CONCURRENT_TASKS} concurrent workers.")
    print(f"Will stop after {MAX_SUCCESSFUL_CRAWLS} successful crawls.")

    os.makedirs(HAR_DIR, exist_ok=True)
    
    state = CrawlState(MAX_SUCCESSFUL_CRAWLS)
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_TASKS)

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        
        # Create the tasks, but don't add them to state.all_tasks yet
        tasks_to_create = []
        for site in sites:
            tasks_to_create.append(crawl_site(site, browser, semaphore, state, len(sites)))
        
        # *** NEW: Add tasks to the state so they can be cancelled ***
        state.all_tasks = tasks_to_create

        try:
            await asyncio.gather(*state.all_tasks)
        except KeyboardInterrupt:
            print("\n!!! Ctrl+C detected! !!!")
            print("Setting stop event. Allowing running tasks to finish cleanly...")
            state.stop_event.set()
            await asyncio.sleep(5)
        
        await browser.close()

    print("\n" + "="*30)
    print("Crawl Complete")
    print(f"Successfully collected: {state.successful_crawls} / {MAX_SUCCESSFUL_CRAWLS} HAR files.")
    print(f"HAR files are saved in: {os.path.abspath(HAR_DIR)}")
    print("="*30)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nMain loop interrupted. Exiting.")