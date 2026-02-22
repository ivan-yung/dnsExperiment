import json
import os
from urllib.parse import urlparse
from collections import Counter

# get second level domain
def get_second_level(hostname):
    parts = hostname.split('.')
    if len(parts) >= 2:
        if len(parts) >= 3 and parts[-2] in ['co', 'com', 'org', 'net', 'gov', 'edu', 'ac']:
            return parts[-3]
        return parts[-2]
    return hostname

# check if request domain is a third party domain
def is_third_party(main_domain, request_domain):
    main_sld = get_second_level(main_domain)
    request_sld = get_second_level(request_domain)
    return main_sld != request_sld

# track third party counts with dictionary
site_third_party_counts = {}

# Frequency map for all third-party cookies across all sites
third_party_cookie_frequency = Counter()


har_files = [f for f in os.listdir('./top100_harfiles') if f.endswith('.har')]
    
if not har_files:
    print("No HAR files found in './top100_harfiles' directory.")
else:
    print(f"Processing {len(har_files)} HAR files...\n")
    
    for har_file in har_files:
        file_path = os.path.join('./top100_harfiles', har_file)
            
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
               
            entries = data.get("log", {}).get("entries", [])
                
            if not entries:
                continue
                
            first_url = entries[0]["request"]["url"]
            main_hostname = urlparse(first_url).netloc
               
            third_party_count = 0
                
            for entry in entries:
                request_url = entry["request"]["url"]
                parsed = urlparse(request_url)
                request_hostname = parsed.netloc

                if is_third_party(main_hostname, request_hostname):
                    third_party_count += 1
                        
                    # parse schema for
                    cookies = entry.get("request", {}).get("cookies", [])
                    for cookie in cookies:
                        cookie_name = cookie.get("name")
                        if cookie_name:
                            third_party_cookie_frequency[cookie_name] += 1
                        
                    # parse schema for Set-Cookie headers
                    response_cookies = entry.get("response", {}).get("cookies", [])
                    for cookie in response_cookies:
                        cookie_name = cookie.get("name")
                        if cookie_name:
                            third_party_cookie_frequency[cookie_name] += 1
                
            site_third_party_counts[har_file] = third_party_count
                
        except json.JSONDecodeError:
            print(f"Error: Could not decode JSON in '{har_file}'. Skipping.")
        
    print("Third Party Requests per site")
    print("--" * 20)
    for site, count in sorted(site_third_party_counts.items()):
        print(f"{site}: {count}")
        
    print("\ntop 10 third party cookies in common")
    print("--" * 20)
    top_10_cookies = third_party_cookie_frequency.most_common(10)
        
    if top_10_cookies:
        for i, (cookie_name, frequency) in enumerate(top_10_cookies, 1):
            print(f"{i}: {cookie_name}  Frequency: {frequency}")
    else:
        print("No third-party cookies found.")