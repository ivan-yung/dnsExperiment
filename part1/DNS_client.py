import socket
import math
import struct
import random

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

TYPE_MAP = {1: "A", 28: "AAAA", 2: "NS", 5: "CNAME", 15: "MX"}
CLASS_MAP = {1: "IN"}

# encode domain name string into DNS QNAME
def encode_dns_name(domain_name):
    parts = domain_name.split('.')
    encoded = b''
    for part in parts:
        encoded += bytes([len(part)]) + part.encode('ascii')
    encoded += b'\x00'
    return encoded

def build_dns_query(domain_name, query_type_str='A'):
    
    # random 16-bit identifier
    id = random.randint(0, 65535)
    
    # iterative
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
    
# decode dns header into string
def decode_DNS_header(string):
    return struct.unpack("!HHHHHH", string[:12])

# extract dns name from returned data
def get_second_level(full_data, offset):
    parts = []
    current_offset = offset
    offset_after_name = -1

    while True:
        length = full_data[current_offset]
        
        # Check for compression pointer (first two bits are 11)
        if (length & 0xC0) == 0xC0:
            if offset_after_name == -1:
                offset_after_name = current_offset + 2
            
            pointer = struct.unpack(">H", full_data[current_offset : current_offset + 2])[0]
            pointer_offset = pointer & 0x3FFF  # Mask out the '11'
            
            # Recursively parse the name at the pointer location
            (name_from_pointer, _) = get_second_level(full_data, pointer_offset)
            parts.append(name_from_pointer)
            break
        
        # Check for null terminator (end of name)
        elif length == 0x00:
            if offset_after_name == -1:
                offset_after_name = current_offset + 1
            break
        
        # This is a standard label
        else:
            current_offset += 1  # Move past length byte
            label = full_data[current_offset : current_offset + length]
            parts.append(label.decode('ascii'))
            current_offset += length

    return ".".join(parts), offset_after_name

# Parse question of DNS Response
def parse_question_section(response_bytes, header_tuple):
    (id, flags, qdcount, ancount, nscount, arcount) = header_tuple
    
    questions_list = []
    
    # The Question after the 12-byte header.
    current_offset = 12 
    
    for _ in range(qdcount):
        qname, new_offset = get_second_level(response_bytes, current_offset)
        
        # Parse the QTYPE and QCLASS
        qtype, qclass = struct.unpack(">HH", response_bytes[new_offset : new_offset + 4])
        
        questions_list.append({
            "name": qname,
            "type": TYPE_MAP.get(qtype, qtype),
            "class": CLASS_MAP.get(qclass, qclass)
        })
        
        current_offset = new_offset + 4
        
    return questions_list, current_offset

# parse resposnse
def parse_response(response):
    decoded_header = decode_DNS_header(response)
    (id, flags, qdcount, ancount, nscount, arcount) = decoded_header
    print("\n--- Parsed Header ---")
    print(f"  ID: {id}, Flags: 0x{flags:04x}")
    print(f"  Counts: Q={qdcount}, A={ancount}, NS={nscount}, Add'l={arcount}")

    questions, answer_start_offset = parse_question_section(response, decoded_header)
           
    print("\n--- Parsed Questions ---")
    for q in questions:
        print(f"  Name:  {q['name']}")
        print(f"  Type:  {q['type']}")
        print(f"  Class: {q['class']}")
        print(f"(Next section starts at byte: {answer_start_offset})")

# Main loop, handles control logic
if __name__ == "__main__":
    payload, query_id = build_dns_query("google.com")
    
    print(f"Payload: {payload.hex(' ')}")
    print(f"Query ID: {query_id}\n")
    
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    
    sock.settimeout(10.0)
    
    response_received = False
    
    for server_name, server_ip, _ in ROOT_SERVERS:
        
        print(f"--- Querying {server_name} ({server_ip}) ---")
        
        try:
            sock.sendto(payload, (server_ip, 53))
            
            response, address = sock.recvfrom(CHUNK)
            
            print(f"\nResponse received from {address}:")
            print(response.hex(' '))
            
            response_received = True

            parse_response(response)
            
            break 
            
        except socket.timeout:
            print(f"Timeout: No response from {server_name} ({server_ip}) within 10 seconds.")
            print("Trying next server...\n")

        except Exception as e:
            print(f"An error occurred while querying {server_name}: {e}")
            print("Trying next server...\n")

    if not response_received:
        print("\nFailed to get a response from any of the root servers.")
        
    sock.close()