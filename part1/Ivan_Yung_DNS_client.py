import socket
import math
import struct
import random
import time
from pprint import pprint

# specify server host and port to connect to
SERVER_HOST = '127.0.0.1'
SERVER_PORT = 5500
CHUNK = 8129


ROOT_SERVERS = [
    ("a.root-servers.net", "198.41.0.4", "2001:503:ba3e::2:30"),
    ("b.root-servers.net", "170.247.170.2", "2801:1b8:10::b"),
    ("c.root-servers.net", "192.33.4.12", "2001:500:2::c"),
    ("d.root-servers.net", "199.7.91.13", "2001:500:2d::d"),
    ("e.root-servers.net", "192.203.230.10", "2001:500:a8::e"),
    ("f.root-servers.net", "192.5.5.241", "2001:500:2f::f"),
    ("g.root-servers.net", "192.112.36.4", "2001:500:12::d0d"),
    ("h.root-servers.net", "198.97.190.53", "2001:500:1::53"),
    ("i.root-servers.net", "192.36.148.17", "2001:7fe::53"),
    ("j.root-servers.net", "192.58.128.30", "2001:503:c27::2:30"),
    ("k.root-servers.net", "193.0.14.129", "2001:7fd::1"),
    ("l.root-servers.net", "199.7.83.42", "2001:500:9f::42"),
    ("m.root-servers.net", "202.12.27.33", "2001:dc3::35"),
]

TYPE_MAP = {1: "A", 2: "NS", 5: "CNAME", 15: "MX", 28: "AAAA"}
CLASS_MAP = {1: "IN"}

# Encodes a domain name string into the DNS QNAME format.
def encode_dns_name(domain_name):
    parts = domain_name.split('.')
    encoded = b''
    for part in parts:
        encoded += bytes([len(part)]) + part.encode('ascii')
    encoded += b'\x00'
    return encoded

def build_dns_query(domain_name, query_type_str='A'):
    id = random.randint(0, 65535)
    #iterative
    flags = 0x0000 
    questionCount = 1
    answerCount = 0
    authorityCount = 0
    additionalCount = 0 

    header = struct.pack(">HHHHHH", id, flags, questionCount, answerCount, authorityCount, additionalCount)

    qname = encode_dns_name(domain_name)
    
    qtype_map = {'A': 1, 'NS': 2, 'CNAME': 5, 'AAAA': 28}
    QTYPE = qtype_map.get(query_type_str, 1)
    QCLASS = 1
    
    question = qname + struct.pack(">HH", QTYPE, QCLASS)

    return header + question, id
    
    
def decode_DNS_header(string):
    return struct.unpack("!HHHHHH", string[:12])

# parse DNS name from 
def parse_dns_name(full_data, offset):
    parts = []
    current_offset = offset
    offset_after_name = -1

    while True:
        length = full_data[current_offset]
        
        if (length & 0xC0) == 0xC0:
            if offset_after_name == -1:
                offset_after_name = current_offset + 2
            
            pointer = struct.unpack(">H", full_data[current_offset : current_offset + 2])[0]
            pointer_offset = pointer & 0x3FFF
            
            (name_from_pointer, _) = parse_dns_name(full_data, pointer_offset)
            parts.append(name_from_pointer)
            break
        
        elif length == 0x00:
            if offset_after_name == -1:
                offset_after_name = current_offset + 1
            break
        
        else:
            current_offset += 1
            label = full_data[current_offset : current_offset + length]
            parts.append(label.decode('ascii'))
            current_offset += length

    return ".".join(parts), offset_after_name

# parse question section of dns response
def parse_question_section(response_bytes, header_tuple):
    (id, flags, qdcount, ancount, nscount, arcount) = header_tuple
    
    questions_list = []
    
    # The Question section always starts immediately after the 12-byte header.
    current_offset = 12 
    
    for _ in range(qdcount):
        # Parse the QNAME
        qname, new_offset = parse_dns_name(response_bytes, current_offset)
        
        qtype, qclass = struct.unpack(">HH", response_bytes[new_offset : new_offset + 4])
        
        # Store the parsed question
        questions_list.append({
            "name": qname,
            "type": TYPE_MAP.get(qtype, qtype),
            "class": CLASS_MAP.get(qclass, qclass)
        })
        
        current_offset = new_offset + 4
    return questions_list, current_offset

# parse RR starting at offset for RDATA 
# - A, AAAA, NS, and CNAME
def parse_resource_record(full_data, offset):
    # Parse the RR Name
    name, offset_after_name = parse_dns_name(full_data, offset)
    
    # handle fixed-size fields
    try:
        type_int, class_int, ttl, rdlength = struct.unpack(
            ">HHLH", full_data[offset_after_name : offset_after_name + 10]
        )
    except struct.error as e:
        print(f"Error unpacking RR header at offset {offset_after_name}: {e}")
        return None, -1
        
    rdata_start_offset = offset_after_name + 10
    rdata_end_offset = rdata_start_offset + rdlength
    
    # Parse RDATA
    rdata_parsed = None
    rdata_raw = full_data[rdata_start_offset : rdata_end_offset]
    
    if type_int == 1:   # A
        if rdlength == 4:
            rdata_parsed = socket.inet_ntoa(rdata_raw)
        else:
            rdata_parsed = f"Malformed A record (length {rdlength})"
            
    elif type_int == 28: # AAAA
        if rdlength == 16:
            rdata_parsed = socket.inet_ntop(socket.AF_INET6, rdata_raw)
        else:
            rdata_parsed = f"Malformed AAAA record (length {rdlength})"
            
    elif type_int == 2:  # NS
        rdata_parsed, _ = parse_dns_name(full_data, rdata_start_offset)
        
    elif type_int == 5:  # CNAME
        rdata_parsed, _ = parse_dns_name(full_data, rdata_start_offset)
        
    else:
        rdata_parsed = rdata_raw.hex(' ')

    record = {
        "name": name,
        "type": TYPE_MAP.get(type_int, type_int),
        "class": CLASS_MAP.get(class_int, class_int),
        "ttl": ttl,
        "rdlength": rdlength,
        "rdata": rdata_parsed
    }
    
    return record, rdata_end_offset

# parse section containing count
def _parse_rr_section(full_data, offset, count):
    records = []
    current_offset = offset
    
    for _ in range(count):
        record, new_offset = parse_resource_record(full_data, current_offset)
        if record:
            records.append(record)
            current_offset = new_offset
        else:
            print(f"Stopping parse of section due to error.")
            break
            
    return records, current_offset


# parse response
def parse_response(response):
    # Parse Header
    decoded_header = decode_DNS_header(response)
    (id, flags, qdcount, ancount, nscount, arcount) = decoded_header
    
    # main data structure to store everything
    parsed_data = {
        "header": {
            "id": id,
            "flags": f"0x{flags:04x}",
            "qdcount": qdcount,
            "ancount": ancount,
            "nscount": nscount,
            "arcount": arcount
        },
        "questions": [],
        "answers": [],
        "authorities": [],
        "additionals": []
    }
    
    print("\n--- Parsed Header ---")
    pprint(parsed_data["header"])

    # Parse Question
    questions, current_offset = parse_question_section(response, decoded_header)
    parsed_data["questions"] = questions
    
    print("\n--- Parsed Questions ---")
    pprint(parsed_data["questions"])

    # Parse Answer section
    answers, current_offset = _parse_rr_section(response, current_offset, ancount)
    parsed_data["answers"] = answers
    
    print("\n--- Parsed Answers ---")
    pprint(parsed_data["answers"])

    # Parse Authority section
    authorities, current_offset = _parse_rr_section(response, current_offset, nscount)
    parsed_data["authorities"] = authorities
    
    print("\n--- Parsed Authorities ---")
    pprint(parsed_data["authorities"])
    
    # Parse Additional section
    additionals, current_offset = _parse_rr_section(response, current_offset, arcount)
    parsed_data["additionals"] = additionals
    
    print("\n--- Parsed Additionals ---")
    pprint(parsed_data["additionals"])
    
    return parsed_data

# Attempt single valid response from a list of servers
def get_response_from_servers(server_ip_list, payload, query_id):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(10.0)
    
    response_bytes = None
    rtt_ms = 0
    
    # Try each server in the list until one responds
    for server_ip in server_ip_list:
        print(f"--- Querying {server_ip} ---")
        try:
            start_time = time.monotonic()
            sock.sendto(payload, (server_ip, 53))
            
            response_bytes, address = sock.recvfrom(CHUNK)
            
            end_time = time.monotonic()
            
            response_id = struct.unpack(">H", response_bytes[:2])[0]
            if response_id != query_id:
                print(f"ID Mismatch! Expected {query_id}, got {response_id}. Ignoring.")
                response_bytes = None
                continue
            
            rtt_ms = (end_time - start_time) * 1000
            print(f"Response received from {address} in {rtt_ms:.2f} ms")
            break
            
        except socket.timeout:
            print(f"Timeout from {server_ip}. Trying next...")
            continue
        except Exception as e:
            print(f"Error querying {server_ip}: {e}. Trying next...")
            continue
            
    sock.close()
    return response_bytes, rtt_ms

# Connect to IP on port 80, measures connection RTT, then 
# send a get request
def make_http_request(ip_address, domain_name):
    print(f"\n==============================================")
    print(f"Attempting HTTP request to {domain_name} ({ip_address})")
    print(f"==============================================")
    
    http_rtt_ms = 0
    
    try:
        # Create a new TCP socket
        http_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        http_sock.settimeout(10.0)
        
        # Measure TCP Connection RTT
        print(f"Connecting to {ip_address}:80...")
        connect_start_time = time.monotonic()
        http_sock.connect((ip_address, 80))
        connect_end_time = time.monotonic()
        
        http_rtt_ms = (connect_end_time - connect_start_time) * 1000
        print(f"TCP connection established in {http_rtt_ms:.2f} ms")
        print(f"**HTTP RTT (Connect): {http_rtt_ms:.2f} ms**")
        
        # Send HTTP GET Request
        http_request = (
            f"GET / HTTP/1.1\r\n"
            f"Host: {domain_name}\r\n"
            f"Connection: close\r\n"
            f"\r\n"
        )
        
        print("\n--- Sending HTTP Request ---")
        print(http_request)
        http_sock.sendall(http_request.encode('utf-8'))
        
        print("--- Receiving HTTP Response ---")
        response = http_sock.recv(4096)
        
        print(response.decode('utf-8', errors='ignore'))
        
        http_sock.close()

    except socket.timeout:
        print(f"Socket timed out during HTTP request to {ip_address}")
    except ConnectionRefusedError:
        print(f"Connection refused by {ip_address}:80. (Server might block port 80)")
    except Exception as e:
        print(f"An error occurred during HTTP request: {e}")
    
    return http_rtt_ms


if __name__ == "__main__":
    
    domain_to_query = "tmz.com"

    servers_to_query = [ip for (name, ip, ipv6) in ROOT_SERVERS]
    
    payload, query_id = build_dns_query(domain_to_query)
    
    print(f"Querying for: {domain_to_query} (Query ID: {query_id})")
    print(f"Payload: {payload.hex(' ')}\n")
    
    final_answer = None
    dns_rtts = []

    # 10 tries
    for i in range(10):
        print(f"\n============= Iteration {i+1} =============")
        
        if not servers_to_query:
            print("Resolution failed: Ran out of servers to query.")
            break

        response_data, rtt = get_response_from_servers(servers_to_query, payload, query_id)
        
        if rtt > 0:
            dns_rtts.append(rtt)
        
        if response_data is None:
            print("\nResolution failed: No servers responded.")
            break
        parsed_data = parse_response(response_data)
        
        if parsed_data['header']['ancount'] > 0:
            for record in parsed_data['answers']:
                if record['type'] == 'A' and record['name'] == domain_to_query:
                    final_answer = record['rdata']
                    break
                # Handle CNAMEs (redirects)
                if record['type'] == 'CNAME' and record['name'] == domain_to_query:
                    print(f"Got CNAME redirect to: {record['rdata']}. Restarting query...")
                    print("Stopping due to CNAME. (Full resolver would restart)")
                    final_answer = f"CNAME to {record['rdata']}"
                    break
            if final_answer:
                break
        
        servers_to_query = []
        
        if parsed_data['header']['arcount'] > 0:
            for record in parsed_data['additionals']:
                if record['type'] == 'A':
                    servers_to_query.append(record['rdata'])
            
            if servers_to_query:
                print(f"Referral: Found {len(servers_to_query)} next-level servers in 'additionals'.")
                continue
                
        if parsed_data['header']['nscount'] > 0:
            print("error, we require a recursive resolve.")
            print("exiting...")
            break
    
    
    if final_answer and not final_answer.startswith("CNAME"):
        print(f"\nResolution Complete: {domain_to_query} -> {final_answer}")
        print(f"==============================================")
        
        http_rtt = make_http_request(final_answer, domain_to_query)
        
    elif final_answer:
         print(f"\n Resolution Stopped: {domain_to_query} -> {final_answer}")
         http_rtt = 0
    else:
        print(f"\n Resolution Failed: Could not find an A record for {domain_to_query}.")
        http_rtt = 0
    if dns_rtts:
        print(f"\n--- DNS RTT Summary ---")
        print(f"Total DNS queries made: {len(dns_rtts)}")
        print(f"Average DNS RTT: {sum(dns_rtts) / len(dns_rtts):.2f} ms")
        print(f"Min DNS RTT: {min(dns_rtts):.2f} ms")
        print(f"Max DNS RTT: {max(dns_rtts):.2f} ms")
    
    if http_rtt > 0:
        print(f"\n--- HTTP RTT Summary ---")
        print(f"HTTP Connection RTT to {domain_to_query} ({final_answer}): {http_rtt:.2f} ms")