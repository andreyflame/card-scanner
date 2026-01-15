"""
Business Card Scanner
Extracts contact information from business card images
"""

import pytesseract
from PIL import Image
import re
import sys
import cv2
import numpy as np


def extract_text_from_card(image_path):
    """
    Extract raw text from business card image using OCR
    Supports both Latin and Cyrillic (Russian) text
    """
    try:
        img = Image.open(image_path)
        
        # Try different PSM (Page Segmentation Mode) values
        # PSM 3 = Fully automatic page segmentation (default)
        # PSM 6 = Assume uniform block of text
        # PSM 11 = Sparse text, find as much as possible
        
        custom_config = r'--oem 3 --psm 3'
        text = pytesseract.image_to_string(img, lang='eng+rus', config=custom_config)
        
        return text
    except Exception as e:
        print(f"Error reading image: {e}")
        return None


def parse_contact_info(text):
    """
    Parse extracted text to find contact information
    Returns dict with name, email, phone, company
    Supports Latin and Cyrillic (Russian) alphabets.
    """
    if not text:
        return None
    
    # Find email addresses
    emails = re.findall(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', text)
    
    # Improved phone number regex for international and local formats
    phone_regex = r'''
        (?:
            (?:\+\d{1,3}[\s\-\.]?)?        # Optional country code with +, 1-3 digits
            (?:\(?\d{1,4}\)?[\s\-\.]?)?    # Optional area/city code in () or not, 1-4 digits
            (?:\d{1,4}[\s\-\.]?){2,4}      # Number groups, generally 2-4 groups of 1-4 digits
        )
    '''
    phones = re.findall(phone_regex, text, re.VERBOSE)
    
    # Clean up phone results
    def normalize_phone(p):
        digits = re.sub(r'\D', '', p)
        return p.strip() if len(digits) >= 7 else None
    
    phones = [normalize_phone(p) for p in phones if normalize_phone(p)]
    
    # Parse name with heuristics
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    
    # Common words that indicate a company or non-person line
    company_keywords = [
        "inc", "llc", "ltd", "corp", "co.", "company", "studio", "group",
        "solutions", "technologies", "technology", "consulting", "agency",
        # Russian keywords
        "ооо", "зао", "пао", "ип", "компания", "группа", "студия",
        "сервис", "управление", "предприятие", "организация", "центр"
    ]
    
    role_keywords = [
        "manager", "director", "engineer", "developer", "designer",
        "consultant", "sales", "marketing", "founder", "ceo", "cto",
        "cfo", "coo", "president", "vp", "officer",
        # Russian keywords
        "менеджер", "директор", "инженер", "разработчик", "дизайнер",
        "консультант", "основатель", "руководитель"
    ]
    
    def looks_like_name(line: str) -> bool:
        # Exclude lines with digits or '@'
        if any(ch.isdigit() for ch in line) or "@" in line:
            return False
        
        # Exclude lines with too many special characters (like logos/brands)
        special_chars = sum(1 for ch in line if not ch.isalnum() and not ch.isspace())
        if special_chars > 2:
            return False
        
        lower = line.lower()
        
        # Exclude obvious non-name lines
        if any(word in lower for word in company_keywords):
            return False
        
        # Require 1-4 words, mostly alphabetic (including Cyrillic)
        parts = [p for p in re.split(r"\s+", line) if p]
        if not (1 <= len(parts) <= 4):
            return False
        
        # Check for Latin or Cyrillic letters
        alpha_count = sum(1 for c in line if c.isalpha())
        alpha_ratio = alpha_count / max(len(line), 1)
        if alpha_ratio < 0.7:
            return False
        
        # Capitalization heuristic (works for both Latin and Cyrillic)
        cap_words = sum(1 for p in parts if p[:1].isupper())
        return cap_words >= 1
    
    def score_name_candidate(line: str) -> int:
        score = 0
        parts = [p for p in re.split(r"\s+", line) if p]
        
        # Prefer 2-3 word names
        if 2 <= len(parts) <= 3:
            score += 3
        elif len(parts) == 1:
            score += 1
        
        # Reward capitalized words
        score += sum(1 for p in parts if p[:1].isupper())
        
        # Small penalty if line contains a role keyword
        if any(k in line.lower() for k in role_keywords):
            score -= 1
        
        return score
    
# Filter and score candidates
    candidates = [(line, lines.index(line)) for line in lines if looks_like_name(line)]
    
    first_name = None
    last_name = None
    full_name = "Unknown"
    
    if candidates:
        # Prefer candidates that appear after company/service keywords
        def smart_score(candidate_tuple):
            line, idx = candidate_tuple
            score = score_name_candidate(line)
            
            # Check if previous lines contain company keywords
            for i in range(max(0, idx-3), idx):
                if any(k in lines[i].lower() for k in company_keywords):
                    score += 5  # Boost score if company name appears before
            
            return score
        
        # Sort by smart score
        candidates_sorted = sorted(candidates, key=smart_score, reverse=True)
        
        # Try to find consecutive name pairs
        found_pair = False
        for i in range(len(candidates_sorted) - 1):
            line1, idx1 = candidates_sorted[i]
            line2, idx2 = candidates_sorted[i+1]
            
            if abs(idx1 - idx2) == 1:  # Consecutive lines
                # Determine which is first/last name
                if idx1 < idx2:
                    first_name = line1
                    last_name = line2
                else:
                    first_name = line2
                    last_name = line1
                full_name = f"{first_name} {last_name}"
                found_pair = True
                break
        
        if not found_pair:
            # Use highest scored single candidate
            best_line, _ = candidates_sorted[0]
            full_name = best_line
            name_parts = full_name.split()
            if len(name_parts) >= 2:
                first_name = name_parts[0]
                last_name = ' '.join(name_parts[1:])
    else:
        # Fallback logic
        fallback = None
        for line in lines:
            lower = line.lower()
            if any(k in lower for k in company_keywords):
                continue
            if "@" in line:
                continue
            if re.search(r"\d", line):
                continue
            fallback = line
            break
        full_name = fallback if fallback else "Unknown"
    
    return {
        'name': full_name,
        'first_name': first_name,
        'last_name': last_name,
        'emails': emails,
        'phones': phones,
        'raw_text': text
    }

def save_to_vcard(contact_info, output_file="contact.vcf"):
    """
    Save contact info to vCard format (.vcf)
    """
    if not contact_info:
        return False
    
    vcard_lines = ["BEGIN:VCARD", "VERSION:3.0"]
    
    # Add name
    if contact_info.get('name') and contact_info['name'] != "Unknown":
        first_name = contact_info.get('first_name', '')
        last_name = contact_info.get('last_name', '')
        output_file = f"out_{first_name}_{last_name}.vcf"
        # If we have separated names, use them
        if first_name and last_name:
            vcard_lines.append(f"FN:{first_name} {last_name}")
            vcard_lines.append(f"N:{last_name};{first_name};;;")
        else:
            # Fallback to splitting the full name
            name_parts = contact_info['name'].split()
            if len(name_parts) >= 2:
                first = name_parts[0]
                last = ' '.join(name_parts[1:])
                vcard_lines.append(f"FN:{contact_info['name']}")
                vcard_lines.append(f"N:{last};{first};;;")
            else:
                vcard_lines.append(f"FN:{contact_info['name']}")
                vcard_lines.append(f"N:{contact_info['name']};;;;")
    
    # Add email
    if contact_info.get('emails'):
        for email in contact_info['emails']:
            vcard_lines.append(f"EMAIL;TYPE=INTERNET:{email}")
    
    # Add phone
    if contact_info.get('phones'):
        for phone in contact_info['phones']:
            vcard_lines.append(f"TEL;TYPE=CELL:{phone}")
    
    vcard_lines.append("END:VCARD")
    
    # Write to file
    try:
        with open(output_file, 'w', encoding='utf-8') as f:
            f.write('\n'.join(vcard_lines))
        print(f"\n✅ Contact saved to {output_file}")
        return True
    except Exception as e:
        print(f"\n❌ Error saving vCard: {e}")
        return False

def main():
    """
    Main function - test with a sample image
    """
    if len(sys.argv) < 2:
        print("Usage: python card_scanner.py <image_path>")
        print("Example: python card_scanner.py business_card.jpg")
        sys.exit(1)
    
    image_path = sys.argv[1]
    
    print(f"Processing: {image_path}")
    print("-" * 50)
    
    # Extract text
    text = extract_text_from_card(image_path)
    
    if text:
        print("Extracted Text:")
        print(text)
        print("-" * 50)
        
        # Parse contact info
        contact = parse_contact_info(text)
        
        print("\nParsed Contact Info:")
        print(f"Name: {contact['name']}")
        if contact.get('first_name') and contact.get('last_name'):
            print(f"  First: {contact['first_name']}, Last: {contact['last_name']}")
        print(f"Emails: {', '.join(contact['emails']) if contact['emails'] else 'None found'}")
        print(f"Phones: {', '.join(contact['phones']) if contact['phones'] else 'None found'}")
        # Save to vCard
        save_to_vcard(contact)
    else:
        print("Failed to extract text from image")

if __name__ == "__main__":
    main()