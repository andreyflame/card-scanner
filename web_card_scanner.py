"""
Business Card Scanner - Web Interface
More reliable than tkinter on macOS
"""

from flask import Flask, render_template, request, send_file, jsonify
import pytesseract
from PIL import Image
import re
import os
from werkzeug.utils import secure_filename
import tempfile

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size
app.config['UPLOAD_FOLDER'] = tempfile.gettempdir()

def extract_text(image_path):
    """
    Extract raw text from business card image using OCR
    Supports both Latin and Cyrillic (Russian) text
    Tries multiple PSM modes and returns the best result
    """
    try:
        img = Image.open(image_path)
        
        # Try different PSM (Page Segmentation Mode) values
        psm_modes = [
            11,  # Sparse text - good for scattered layouts
            3,   # Fully automatic - good for structured cards
            6,   # Uniform block - good for dense text
        ]
        
        results = []
        
        for psm in psm_modes:
            try:
                config = f'--oem 3 --psm {psm}'
                text = pytesseract.image_to_string(img, lang='eng+rus', config=config)
                
                # Score the result
                score = score_ocr_result(text)
                results.append((text, score, psm))
                
                print(f"PSM {psm}: score={score:.1f}, chars={len(text)}")
            except Exception as e:
                print(f"PSM {psm} failed: {e}")
                continue
        
        if not results:
            return ""
        
        # Return the text with highest score
        best_result = max(results, key=lambda x: x[1])
        print(f"✓ Selected PSM {best_result[2]} (score: {best_result[1]:.1f})")
        
        return best_result[0]
        
    except Exception as e:
        print(f"Error reading image: {e}")
        return None


def score_ocr_result(text):
    """
    Score OCR result based on useful content
    Higher score = better result
    """
    if not text or not text.strip():
        return 0
    
    score = 0
    debug_info = {}
    
    # Find emails (very high value)
    emails = re.findall(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', text)
    email_score = len(emails) * 100
    score += email_score
    debug_info['emails'] = (len(emails), email_score)
    
    # Find phone numbers (high value)
    phone_regex = r'''
        (?:
            (?:\+\d{1,3}[\s\-\.]?)?
            (?:\(?\d{1,4}\)?[\s\-\.]?)?
            (?:\d{1,4}[\s\-\.]?){2,4}
        )
    '''
    phones = re.findall(phone_regex, text, re.VERBOSE)
    valid_phones = []
    for p in phones:
        digits = re.sub(r'\D', '', p)
        if len(digits) >= 7:
            valid_phones.append(p)
    phone_score = len(valid_phones) * 50
    score += phone_score
    debug_info['phones'] = (len(valid_phones), phone_score)
    
    # Count meaningful text lines (names, titles, etc.)
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    meaningful_lines = 0
    for line in lines:
        # Lines with letters and reasonable length
        if any(c.isalpha() for c in line) and 3 <= len(line) <= 100:
            meaningful_lines += 1
    line_score = meaningful_lines * 5
    score += line_score
    debug_info['lines'] = (meaningful_lines, line_score)
    
    # Count alphabetic characters (both Latin and Cyrillic)
    latin_count = sum(1 for c in text if 'a' <= c.lower() <= 'z')
    cyrillic_count = sum(1 for c in text if 'а' <= c.lower() <= 'я' or c in 'ёЁ')
    
    latin_score = latin_count * 0.3
    cyrillic_score = cyrillic_count * 0.8  # Much higher weight - Cyrillic names are critical!
    score += latin_score + cyrillic_score
    debug_info['chars'] = f"L:{latin_count}({latin_score:.1f}) C:{cyrillic_count}({cyrillic_score:.1f})"
    
    # Bonus for having Cyrillic names (important for Russian cards)
    cyrillic_lines = [line for line in lines if any('а' <= c.lower() <= 'я' or c in 'ёЁ' for c in line)]
    cyrillic_line_score = len(cyrillic_lines) * 20  # Doubled from 10
    score += cyrillic_line_score
    debug_info['cyrillic_lines'] = (len(cyrillic_lines), cyrillic_line_score)
    
    # Penalty for excessive junk characters
    total_chars = len(text)
    junk_penalty = 1.0
    if total_chars > 0:
        # Count really weird characters (not alphanumeric, space, or common punctuation)
        common_chars = set('.,;:!?-()/@+\n ')
        junk_count = sum(1 for c in text if not c.isalnum() and c not in common_chars)
        junk_ratio = junk_count / total_chars
        
        if junk_ratio > 0.2:  # More than 20% junk
            junk_penalty = 0.6
            debug_info['junk_penalty'] = f"{junk_ratio:.1%} -> x{junk_penalty}"
    
    # Bonus for having both name-like content and contact info
    has_contact = len(emails) > 0 or len(valid_phones) > 0
    # Check for name-like content (2-3 words with capitals)
    has_name_like = any(line for line in lines if len(line.split()) in [2, 3] and any(c.isupper() for c in line))
    
    contact_bonus = 1.0
    if has_contact and has_name_like:
        contact_bonus = 1.3
        debug_info['contact_bonus'] = 'x1.3'
    
    # Big bonus if we have both Latin and Cyrillic (mixed language cards)
    mixed_bonus = 1.0
    if latin_count > 10 and cyrillic_count > 10:
        mixed_bonus = 1.2
        debug_info['mixed_bonus'] = 'x1.2'
    
    final_score = score * junk_penalty * contact_bonus * mixed_bonus
    
    # Print debug info
    print(f"  Details: emails={debug_info.get('emails', (0,0))}, phones={debug_info.get('phones', (0,0))}, "
          f"{debug_info.get('chars', '')}, cyr_lines={debug_info.get('cyrillic_lines', (0,0))}")
    
    return final_score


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

def create_vcard(contact_info):
    """Create vCard content"""
    vcard_lines = ["BEGIN:VCARD", "VERSION:3.0"]
    
    if contact_info['name'] != "Unknown":
        vcard_lines.append(f"FN:{contact_info['name']}")
        vcard_lines.append(f"N:{contact_info['name']};;;;")
    
    for email in contact_info.get('emails', []):
        vcard_lines.append(f"EMAIL;TYPE=INTERNET:{email}")
    
    for phone in contact_info.get('phones', []):
        vcard_lines.append(f"TEL;TYPE=CELL:{phone}")
    
    vcard_lines.append("END:VCARD")
    
    return '\n'.join(vcard_lines)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/scan', methods=['POST'])
def scan():
    if 'file' not in request.files:
        return jsonify({'error': 'No file uploaded'}), 400
    
    file = request.files['file']
    
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400
    
    try:
        # Save uploaded file
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)
        
        # Extract text
        text = extract_text(filepath)
        
        if not text or not text.strip():
            return jsonify({'error': 'No text detected in image'}), 400
        
        # Parse contact info
        contact_info = parse_contact_info(text)
        
        # Clean up
        os.remove(filepath)
        
        return jsonify({
            'success': True,
            'contact': contact_info
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/download', methods=['POST'])
def download():
    data = request.json
    contact_info = data.get('contact')
    
    if not contact_info:
        return jsonify({'error': 'No contact data'}), 400
    
    # Create vCard
    vcard_content = create_vcard(contact_info)
    
    # Save to temp file
    temp_file = tempfile.NamedTemporaryFile(mode='w', suffix='.vcf', delete=False, encoding='utf-8')
    temp_file.write(vcard_content)
    temp_file.close()
    
    return send_file(temp_file.name, 
                    as_attachment=True, 
                    download_name=f"{contact_info['name']}.vcf",
                    mimetype='text/vcard')

if __name__ == '__main__':
    # Create templates directory
    os.makedirs('templates', exist_ok=True)
    
    # Create HTML template
    html_content = '''<!DOCTYPE html>
<html>
<head>
    <title>Business Card Scanner</title>
    <meta charset="UTF-8">
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }
        .container {
            max-width: 900px;
            margin: 0 auto;
            background: white;
            padding: 40px;
            border-radius: 15px;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
        }
        h1 {
            color: #333;
            text-align: center;
            margin-bottom: 10px;
            font-size: 32px;
        }
        .subtitle {
            text-align: center;
            color: #666;
            margin-bottom: 30px;
            font-size: 14px;
        }
        .upload-area {
            border: 3px dashed #4CAF50;
            border-radius: 15px;
            padding: 50px;
            text-align: center;
            margin: 20px 0;
            cursor: pointer;
            transition: all 0.3s;
            background: #f9f9f9;
        }
        .upload-area:hover {
            background: #f0f0f0;
            border-color: #45a049;
        }
        .upload-area.dragging {
            background: #e8f5e9;
            border-color: #2196F3;
            transform: scale(1.02);
        }
        .upload-icon {
            font-size: 48px;
            margin-bottom: 10px;
        }
        .upload-text {
            font-size: 16px;
            color: #666;
            margin-bottom: 5px;
        }
        .upload-subtext {
            font-size: 13px;
            color: #999;
        }
        #preview {
            max-width: 100%;
            max-height: 400px;
            margin: 20px auto;
            display: none;
            border-radius: 10px;
            box-shadow: 0 4px 15px rgba(0,0,0,0.2);
        }
        .preview-container {
            text-align: center;
            margin: 20px 0;
        }
        .button-group {
            text-align: center;
            margin: 20px 0;
        }
        button {
            background: #4CAF50;
            color: white;
            border: none;
            padding: 14px 35px;
            font-size: 16px;
            border-radius: 8px;
            cursor: pointer;
            margin: 10px 5px;
            transition: all 0.3s;
            font-weight: 600;
            box-shadow: 0 4px 15px rgba(76, 175, 80, 0.3);
        }
        button:hover {
            background: #45a049;
            transform: translateY(-2px);
            box-shadow: 0 6px 20px rgba(76, 175, 80, 0.4);
        }
        button:disabled {
            background: #ccc;
            cursor: not-allowed;
            transform: none;
            box-shadow: none;
        }
        .scan-btn {
            background: #2196F3;
            box-shadow: 0 4px 15px rgba(33, 150, 243, 0.3);
        }
        .scan-btn:hover {
            background: #0b7dda;
            box-shadow: 0 6px 20px rgba(33, 150, 243, 0.4);
        }
        .download-btn {
            background: #FF9800;
            box-shadow: 0 4px 15px rgba(255, 152, 0, 0.3);
        }
        .download-btn:hover {
            background: #e68900;
            box-shadow: 0 6px 20px rgba(255, 152, 0, 0.4);
        }
        .results {
            margin-top: 30px;
            padding: 25px;
            background: #f9f9f9;
            border-radius: 10px;
            display: none;
            animation: fadeIn 0.5s;
        }
        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(20px); }
            to { opacity: 1; transform: translateY(0); }
        }
        .results h2 {
            color: #333;
            margin-bottom: 20px;
            font-size: 22px;
        }
        .info-item {
            margin: 15px 0;
            padding: 15px;
            background: white;
            border-left: 4px solid #4CAF50;
            border-radius: 5px;
            box-shadow: 0 2px 5px rgba(0,0,0,0.1);
        }
        .info-label {
            font-weight: 600;
            color: #555;
            margin-bottom: 5px;
        }
        .info-value {
            color: #333;
            font-size: 15px;
            line-height: 1.6;
        }
        .raw-text {
            margin-top: 20px;
            padding: 20px;
            background: #2c3e50;
            color: #ecf0f1;
            border-radius: 8px;
            font-family: 'Monaco', 'Courier New', monospace;
            font-size: 12px;
            white-space: pre-wrap;
            max-height: 250px;
            overflow-y: auto;
            line-height: 1.5;
        }
        .raw-text-header {
            color: #bdc3c7;
            margin-bottom: 10px;
            font-weight: 600;
        }
        .loading {
            display: none;
            text-align: center;
            margin: 30px 0;
        }
        .spinner {
            border: 4px solid #f3f3f3;
            border-top: 4px solid #4CAF50;
            border-radius: 50%;
            width: 50px;
            height: 50px;
            animation: spin 1s linear infinite;
            margin: 0 auto 15px;
        }
        @keyframes spin {
            0% { transform: rotate(0deg); }
            100% { transform: rotate(360deg); }
        }
        .loading-text {
            color: #666;
            font-size: 16px;
        }
        .error {
            background: #ffebee;
            color: #c62828;
            padding: 15px;
            border-radius: 8px;
            margin: 20px 0;
            border-left: 4px solid #c62828;
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>📇 Business Card Scanner</h1>
        <p class="subtitle">Upload a business card image to extract contact information</p>
        
        <div class="upload-area" id="uploadArea">
            <div class="upload-icon">📤</div>
            <p class="upload-text">Drag and drop your business card here</p>
            <p class="upload-subtext">or click to browse (JPG, PNG, GIF, BMP)</p>
            <input type="file" id="fileInput" accept="image/*" style="display:none;">
        </div>
        
        <div class="preview-container">
            <img id="preview" />
        </div>
        
        <div class="button-group">
            <button id="scanBtn" class="scan-btn" style="display:none;" onclick="scanCard()">🔍 Scan Card</button>
        </div>
        
        <div class="loading" id="loading">
            <div class="spinner"></div>
            <p class="loading-text">Scanning card...</p>
        </div>
        
        <div class="results" id="results">
            <h2>📋 Extracted Information</h2>
            <div id="contactInfo"></div>
            <div class="raw-text">
                <div class="raw-text-header">Raw OCR Text:</div>
                <div id="rawText"></div>
            </div>
            <div class="button-group">
                <button class="download-btn" onclick="downloadVCard()">💾 Download vCard</button>
            </div>
        </div>
    </div>

    <script>
        let selectedFile = null;
        let contactData = null;
        
        const uploadArea = document.getElementById('uploadArea');
        const fileInput = document.getElementById('fileInput');
        const preview = document.getElementById('preview');
        const scanBtn = document.getElementById('scanBtn');
        const loading = document.getElementById('loading');
        const results = document.getElementById('results');
        
        // Click to upload
        uploadArea.addEventListener('click', () => fileInput.click());
        
        // File selected
        fileInput.addEventListener('change', (e) => {
            if (e.target.files.length > 0) {
                handleFile(e.target.files[0]);
            }
        });
        
        // Drag and drop
        uploadArea.addEventListener('dragover', (e) => {
            e.preventDefault();
            uploadArea.classList.add('dragging');
        });
        
        uploadArea.addEventListener('dragleave', () => {
            uploadArea.classList.remove('dragging');
        });
        
        uploadArea.addEventListener('drop', (e) => {
            e.preventDefault();
            uploadArea.classList.remove('dragging');
            if (e.dataTransfer.files.length > 0) {
                handleFile(e.dataTransfer.files[0]);
            }
        });
        
        function handleFile(file) {
            // Validate file type
            if (!file.type.startsWith('image/')) {
                alert('Please select an image file');
                return;
            }
            
            selectedFile = file;
            
            // Show preview
            const reader = new FileReader();
            reader.onload = (e) => {
                preview.src = e.target.result;
                preview.style.display = 'block';
                scanBtn.style.display = 'inline-block';
                results.style.display = 'none';
            };
            reader.readAsDataURL(file);
        }
        
        async function scanCard() {
            if (!selectedFile) return;
            
            loading.style.display = 'block';
            scanBtn.disabled = true;
            results.style.display = 'none';
            
            const formData = new FormData();
            formData.append('file', selectedFile);
            
            try {
                const response = await fetch('/scan', {
                    method: 'POST',
                    body: formData
                });
                
                const data = await response.json();
                
                if (data.success) {
                    contactData = data.contact;
                    displayResults(data.contact);
                } else {
                    alert('Error: ' + (data.error || 'Unknown error'));
                }
            } catch (error) {
                alert('Scan failed: ' + error);
            } finally {
                loading.style.display = 'none';
                scanBtn.disabled = false;
            }
        }
        
        function displayResults(contact) {
            let html = '';
            
            html += `<div class="info-item">
                        <div class="info-label">Name:</div>
                        <div class="info-value">${contact.name}</div>
                     </div>`;
            
            if (contact.emails && contact.emails.length > 0) {
                html += `<div class="info-item">
                            <div class="info-label">Email${contact.emails.length > 1 ? 's' : ''}:</div>
                            <div class="info-value">`;
                contact.emails.forEach(email => {
                    html += `📧 ${email}<br>`;
                });
                html += `</div></div>`;
            }
            
            if (contact.phones && contact.phones.length > 0) {
                html += `<div class="info-item">
                            <div class="info-label">Phone${contact.phones.length > 1 ? 's' : ''}:</div>
                            <div class="info-value">`;
                contact.phones.forEach(phone => {
                    html += `📞 ${phone}<br>`;
                });
                html += `</div></div>`;
            }
            
            document.getElementById('contactInfo').innerHTML = html;
            document.getElementById('rawText').textContent = contact.raw_text;
            results.style.display = 'block';
        }
        
        async function downloadVCard() {
            if (!contactData) return;
            
            try {
                const response = await fetch('/download', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({ contact: contactData })
                });
                
                const blob = await response.blob();
                const url = window.URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = `${contactData.name}.vcf`;
                document.body.appendChild(a);
                a.click();
                window.URL.revokeObjectURL(url);
                document.body.removeChild(a);
            } catch (error) {
                alert('Download failed: ' + error);
            }
        }
    </script>
</body>
</html>'''
    
    with open('templates/index.html', 'w', encoding='utf-8') as f:
        f.write(html_content)
    
    print("\n" + "="*60)
    print("🚀 Business Card Scanner - Web Interface")
    print("="*60)
    print("\n📱 Open your browser and go to:")
    print("\n   http://127.0.0.1:5000")
    print("\n   or")
    print("\n   http://localhost:5000\n")
    print("="*60)
    print("\nPress Ctrl+C to stop the server\n")
    
    app.run(debug=True, port=5000, use_reloader=False)