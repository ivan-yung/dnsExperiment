import csv
import os
import re
import asyncio
from urllib.parse import urlparse
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

CSV_FILE_NAME = 'top-1m.csv' 
HAR_DIR = './top100_harfiles'
MAX_CONCURRENT_TASKS = 10 # 10 workers
PAGE_LOAD_TIMEOUT = 30000 # 30 second timeout per link

# success, processed, and failed counters
success = 0
total_processed = 0
failed_sites = []
success_lock = asyncio.Lock()
class CrawlComplete(Exception):
    pass

# This function handles potential errors created when shutting
# down async playwright processes (threads not killed gracefully)
def my_exception_handler(loop, context):
    exception = context.get('exception')
    message = context.get('message', '')
    
    # Common errors from playwright shutdowns
    expected_errors = [
        'PlaywrightTimeoutError',
        'ERR_ABORTED',
        'frame was detached',
        'page, context or browser has been closed',
        'Target page, context or browser has been closed',
        'Browser has been closed',
        'Context or browser has been closed'
    ]
    
    is_expected = False
    if isinstance(exception, PlaywrightTimeoutError):
        is_expected = True
    elif exception:
        exception_str = str(exception)
        is_expected = any(err in exception_str for err in expected_errors)
    elif message:
        is_expected = any(err in message for err in expected_errors)
    
    if not is_expected:
        print(f"ERROR in asyncio loop: {message}")
        if exception:
            print(f"Exception details: {exception}")

# parse csv file
def get_sites_from_csv(filename):
    sites = []
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            for i, row in enumerate(reader):
                if row and len(row) > 1:
                    site = row[1].strip()
                    if site:
                        sites.append(site)
    except FileNotFoundError:
        print(f"ERROR: CSV file '{filename}' not found.")
        return None
    except Exception as e:
        print(f"ERROR: Error reading CSV file: {e}")
        return None
    
    if not sites:
        print("WARNING: No sites were loaded from the CSV.")
    return sites

# replace unknown char with underscores
def create_safe_filename(url):
    domain = urlparse(url).netloc
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', domain)
    return f"{safe_name}.har"

# async site crawler
async def fetch_site(semaphore, browser, site_url, rank):
    global success, total_processed, failed_sites
    
    # Check if we should even start
    async with success_lock:
        if success >= 100:
            return

    async with semaphore:
        # Check again after acquiring semaphore
        async with success_lock:
            if success >= 100:
                return
            total_processed += 1

        url = f'https://{site_url}'
            
        har_filename = create_safe_filename(url)
        har_path = os.path.join(HAR_DIR, har_filename)
        
        print(f"[Attempt {rank}] STARTING: {url}")
        
        context = None
        technical_success = False
        
        try:
            context = await browser.new_context(
                record_har_path=har_path,
                ignore_https_errors=True
            )
            page = await context.new_page()
            await page.goto(url, wait_until='load', timeout=PAGE_LOAD_TIMEOUT)
            
            technical_success = True

        except PlaywrightTimeoutError:
            print(f"[FAILED] TimeoutError: {url}")
        except asyncio.CancelledError:
            print(f"[CANCELLED] Task cancelled: {url}")
            if context:
                try:
                    await context.close()
                except Exception:
                    pass
            raise
        except Exception as e:
            print(f"[FAILED] Error on {url}: {type(e).__name__} - {str(e)[:100]}...")
        finally:
            if context:
                try:
                    await context.close()
                except Exception:
                    pass
        
        should_save = False
        
        if technical_success:
            # Use lock to safely check and increment the counter
            async with success_lock:
                if success < 100:
                    success += 1
                    should_save = True
                    print(f"[SUCCESS {success}/100] CAPTURED: {url}")
                    
                    # completed crawl
                    if success == 100:
                        raise CrawlComplete()
                else:
                    print(f"[SKIPPED] Hit limit, not saving: {url}")
        
        else:
            failed_sites.append(site_url)

        # Clean up failed or skipped HAR files
        if not should_save and os.path.exists(har_path):
            try:
                os.remove(har_path)
                if not technical_success:
                    print(f"[DELETED] Unsuccessful HAR: {har_path}")
                else:
                    print(f"[DELETED] Skipped (over-limit) HAR: {har_path}")
            except asyncio.CancelledError:
                raise

# The main function 
async def main():
    global success_lock, failed_sites
    
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(my_exception_handler)
    
    sites = get_sites_from_csv(CSV_FILE_NAME)
    
    os.makedirs(HAR_DIR, exist_ok=True)
    
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_TASKS)
    
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        
        tasks = []
        task_iterator = asyncio.as_completed([])
        crawl_complete = False
        
        try:
            # Create tasks in batches to avoid creating all 1M tasks at once
            for i, site in enumerate(sites):
                async with success_lock:
                    if success >= 100:
                        crawl_complete = True
                        break
                
                task = asyncio.create_task(fetch_site(semaphore, browser, site, i + 1))
                tasks.append(task)
                
                # Process completed tasks periodically
                if len(tasks) >= MAX_CONCURRENT_TASKS * 3:
                    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED,timeout=0.1)
                    
                    for task_future in done:
                        try:
                            await task_future
                        except CrawlComplete:
                            print(f"--- Hit 100 successes, Shutting down ---")
                            crawl_complete = True
                            break
                        except asyncio.CancelledError:
                            pass
                        except Exception as e:
                            print(f"ERROR: A task failed unexpectedly: {e}")
                    
                    if crawl_complete:
                        break
                    
                    tasks = list(pending)
            
            # wait for child processes to finish
            if not crawl_complete and tasks:
                done, pending = await asyncio.wait(tasks)
                for task_future in done:
                    try:
                        await task_future
                    except (CrawlComplete, asyncio.CancelledError):
                        pass
        finally:
            # kill the extra jobs
            if tasks:
                print("Cancelling remaining tasks")
                cancelled = 0
                for task in tasks:
                    if not task.done():
                        task.cancel()
                        cancelled += 1
                
                if cancelled > 0:
                    print(f"Cancelled {cancelled} tasks. Waiting for cleanup...")
                    await asyncio.sleep(0.5)
                    await asyncio.gather(*tasks, return_exceptions=True)
            
            await browser.close()
            print("Browser closed, Exiting")

    print("\n" + "="*30)
    if failed_sites:
        print(f"--- {len(failed_sites)} FAILED SITES ---")
        for i, site in enumerate(failed_sites, 1):
            print(f" {i}. {site}")
    print("="*30)
    print("Crawl Complete")
    print(f"{success} / 100 HAR files.")
    print(f"{total_processed} sites processed")

# Ensure there are 100 har files, and remove extras by recently created
def clean_har_dir(max_files):
    har_files = [f for f in os.listdir(HAR_DIR) if f.endswith('.har')]
    
    if len(har_files) <= max_files:
        return
    
    file_info = []
    for filename in har_files:
        filepath = os.path.join(HAR_DIR, filename)
        try:
            creation_time = os.path.getctime(filepath)
            file_info.append((filepath, creation_time, filename))
        except OSError as e:
            print(f"WARNING: Could not get info for {filename}: {e}")
    
    file_info.sort(key=lambda x: x[1])
    
    extras = len(file_info) - max_files
    extra_files = file_info[-extras:]
    
    deleted = 0
    for filepath, _, filename in extra_files:
        os.remove(filepath)
        deleted += 1
    
if __name__ == "__main__":
    asyncio.run(main())
    clean_har_dir(100)