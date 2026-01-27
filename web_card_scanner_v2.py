"""
Business Card Scanner - Web Interface with Manual Cropping
Allows iterative crop-and-scan for multiple cards
"""

from flask import Flask, render_template, request, send_file, jsonify
import pytesseract
from PIL import Image
import re
import os
from werkzeug.utils import secure_filename
import tempfile
import base64
from io import BytesIO

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max
app.config['UPLOAD_FOLDER'] = tempfile.gettempdir()

def extract_text(image_path):
    """
    Extract raw text using OCR with multiple PSM modes
    """
    try:
        img = Image.open(image_path)
        
        psm_modes = [11, 3, 6]
        results = []
        
        for psm in psm_modes:
            try:
                config = f'--oem 3 --psm {psm}'
                text = pytesseract.image_to_string(img, lang='eng+rus', config=config)
                score = score_ocr_result(text)
                results.append((text, score, psm))
                print(f"PSM {psm}: score={score:.1f}, chars={len(text)}")
            except Exception as e:
                print(f"PSM {psm} failed: {e}")
                continue
        
        if not results:
            return ""
        
        best_result = max(results, key=lambda x: x[1])
        print(f"✓ Selected PSM {best_result[2]} (score: {best_result[1]:.1f})")
        
        return best_result[0]
        
    except Exception as e:
        print(f"Error: {e}")
        return None

def score_ocr_result(text):
    """Score OCR result"""
    if not text or not text.strip():
        return 0
    
    score = 0
    debug_info = {}
    
    emails = re.findall(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', text)
    email_score = len(emails) * 100
    score += email_score
    debug_info['emails'] = (len(emails), email_score)
    
    phone_regex = r'(?:(?:\+\d{1,3}[\s\-\.]?)?(?:\(?\d{1,4}\)?[\s\-\.]?)?(?:\d{1,4}[\s\-\.]?){2,4})'
    phones = re.findall(phone_regex, text, re.VERBOSE)
    valid_phones = [p for p in phones if len(re.sub(r'\D', '', p)) >= 7]
    phone_score = len(valid_phones) * 50
    score += phone_score
    debug_info['phones'] = (len(valid_phones), phone_score)
    
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    meaningful_lines = sum(1 for line in lines if any(c.isalpha() for c in line) and 3 <= len(line) <= 100)
    line_score = meaningful_lines * 5
    score += line_score
    
    latin_count = sum(1 for c in text if 'a' <= c.lower() <= 'z')
    cyrillic_count = sum(1 for c in text if 'а' <= c.lower() <= 'я' or c in 'ёЁ')
    
    latin_score = latin_count * 0.3
    cyrillic_score = cyrillic_count * 0.8
    score += latin_score + cyrillic_score
    
    cyrillic_lines = [line for line in lines if any('а' <= c.lower() <= 'я' or c in 'ёЁ' for c in line)]
    cyrillic_line_score = len(cyrillic_lines) * 20
    score += cyrillic_line_score
    
    total_chars = len(text)
    junk_penalty = 1.0
    if total_chars > 0:
        common_chars = set('.,;:!?-()/@+\n ')
        junk_count = sum(1 for c in text if not c.isalnum() and c not in common_chars)
        junk_ratio = junk_count / total_chars
        if junk_ratio > 0.2:
            junk_penalty = 0.6
    
    has_contact = len(emails) > 0 or len(valid_phones) > 0
    has_name_like = any(line for line in lines if len(line.split()) in [2, 3] and any(c.isupper() for c in line))
    
    contact_bonus = 1.3 if (has_contact and has_name_like) else 1.0
    mixed_bonus = 1.2 if (latin_count > 10 and cyrillic_count > 10) else 1.0
    
    final_score = score * junk_penalty * contact_bonus * mixed_bonus
    
    print(f"  Details: emails={debug_info.get('emails', (0,0))}, phones={debug_info.get('phones', (0,0))}, "
          f"L:{latin_count}({latin_score:.1f}) C:{cyrillic_count}({cyrillic_score:.1f}), cyr_lines=({len(cyrillic_lines)}, {cyrillic_line_score})")
    
    return final_score

def parse_contact_info(text):
    """Parse contact information - same as before"""
    if not text:
        return None
    
    emails = re.findall(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', text)
    
    phone_regex = r'''(?:(?:\+\d{1,3}[\s\-\.]?)?(?:\(?\d{1,4}\)?[\s\-\.]?)?(?:\d{1,4}[\s\-\.]?){2,4})'''
    phones = re.findall(phone_regex, text, re.VERBOSE)
    phones = [p.strip() for p in phones if len(re.sub(r'\D', '', p)) >= 7]
    
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    
    company_keywords = [
        "inc", "llc", "ltd", "corp", "co.", "company", "studio", "group",
        "ооо", "зао", "пао", "компания", "группа", "сервис", "управление"
    ]
    
    # Simplified name extraction
    name = "Unknown"
    for line in lines:
        if any(ch.isdigit() for ch in line) or "@" in line:
            continue
        special_chars = sum(1 for ch in line if not ch.isalnum() and not ch.isspace())
        if special_chars > 2:
            continue
        lower = line.lower()
        if any(k in lower for k in company_keywords):
            continue
        parts = line.split()
        if 1 <= len(parts) <= 4:
            alpha_count = sum(1 for c in line if c.isalpha())
            if alpha_count / max(len(line), 1) > 0.6:
                name = line
                break
    
    return {
        'name': name,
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

@app.route('/crop_and_scan', methods=['POST'])
def crop_and_scan():
    """Crop a region and scan it"""
    try:
        data = request.json
        
        # Get base64 image data
        image_data = data.get('image')
        crop_data = data.get('crop')
        
        if not image_data or not crop_data:
            return jsonify({'error': 'Missing image or crop data'}), 400
        
        # Decode base64 image
        image_data = image_data.split(',')[1] if ',' in image_data else image_data
        img_bytes = base64.b64decode(image_data)
        img = Image.open(BytesIO(img_bytes))
        
        # Crop the region
        x = int(crop_data['x'])
        y = int(crop_data['y'])
        width = int(crop_data['width'])
        height = int(crop_data['height'])
        
        cropped = img.crop((x, y, x + width, y + height))
        
        # Save temporarily
        temp_path = os.path.join(app.config['UPLOAD_FOLDER'], 'temp_crop.png')
        cropped.save(temp_path)
        
        # OCR
        text = extract_text(temp_path)
        
        # Clean up
        os.remove(temp_path)
        
        if not text or not text.strip():
            return jsonify({'error': 'No text detected'}), 400
        
        # Parse
        contact_info = parse_contact_info(text)
        
        return jsonify({
            'success': True,
            'contact': contact_info
        })
        
    except Exception as e:
        print(f"Error in crop_and_scan: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

@app.route('/download', methods=['POST'])
def download():
    data = request.json
    contact_info = data.get('contact')
    
    if not contact_info:
        return jsonify({'error': 'No contact data'}), 400
    
    vcard_content = create_vcard(contact_info)
    
    temp_file = tempfile.NamedTemporaryFile(mode='w', suffix='.vcf', delete=False, encoding='utf-8')
    temp_file.write(vcard_content)
    temp_file.close()
    
    return send_file(temp_file.name, 
                    as_attachment=True, 
                    download_name=f"{contact_info['name']}.vcf",
                    mimetype='text/vcard')

if __name__ == '__main__':
    os.makedirs('templates', exist_ok=True)
    
    html_content = '''<!DOCTYPE html>
<html>
<head>
    <title>Business Card Scanner - Crop & Scan</title>
    <meta charset="UTF-8">
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }
        .container {
            max-width: 1100px;
            margin: 0 auto;
            background: white;
            padding: 40px;
            border-radius: 15px;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
        }
        h1 { color: #333; text-align: center; margin-bottom: 10px; font-size: 32px; }
        .subtitle { text-align: center; color: #666; margin-bottom: 30px; font-size: 14px; }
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
        .upload-area:hover { background: #f0f0f0; border-color: #45a049; }
        .upload-icon { font-size: 48px; margin-bottom: 10px; }
        
        .canvas-container {
            position: relative;
            display: inline-block;
            margin: 20px auto;
        }
        #imageCanvas {
            max-width: 100%;
            border: 2px solid #ddd;
            border-radius: 8px;
            cursor: crosshair;
            display: none;
        }
        .instructions {
            background: #e3f2fd;
            padding: 15px;
            border-radius: 8px;
            margin: 20px 0;
            display: none;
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
        }
        button:hover:not(:disabled) { background: #45a049; transform: translateY(-2px); }
        button:disabled { background: #ccc; cursor: not-allowed; }
        .scan-btn { background: #2196F3; }
        .scan-btn:hover:not(:disabled) { background: #0b7dda; }
        .download-btn { background: #FF9800; }
        .download-btn:hover:not(:disabled) { background: #e68900; }
        
        .contact-card {
            background: #f9f9f9;
            padding: 20px;
            margin: 15px 0;
            border-radius: 10px;
            border-left: 4px solid #4CAF50;
        }
        .contact-card h3 { color: #333; margin-bottom: 15px; }
        .info-item { margin: 10px 0; padding: 10px; background: white; border-radius: 5px; }
        .info-label { font-weight: 600; color: #555; margin-bottom: 5px; }
        
        .loading { display: none; text-align: center; margin: 30px 0; }
        .spinner {
            border: 4px solid #f3f3f3;
            border-top: 4px solid #4CAF50;
            border-radius: 50%;
            width: 50px;
            height: 50px;
            animation: spin 1s linear infinite;
            margin: 0 auto 15px;
        }
        @keyframes spin { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
    </style>
</head>
<body>
    <div class="container">
        <h1>📇 Business Card Scanner</h1>
        <p class="subtitle">Crop & Scan - Select each card region individually</p>
        
        <div class="upload-area" id="uploadArea">
            <div class="upload-icon">📤</div>
            <p>Drag and drop image or click to browse</p>
            <input type="file" id="fileInput" accept="image/*" style="display:none;">
        </div>
        
        <div class="instructions" id="instructions">
            <strong>📍 How to use:</strong>
            <p>1. Click and drag to draw a rectangle around a card</p>
            <p>2. Click "Scan This Card" to extract information</p>
            <p>3. Repeat for additional cards on the same image</p>
        </div>
        
        <div style="text-align: center;">
            <canvas id="imageCanvas"></canvas>
        </div>
        
        <div style="text-align: center;">
            <button id="scanBtn" class="scan-btn" style="display:none;" onclick="scanSelection()">🔍 Scan This Card</button>
            <button id="resetBtn" style="display:none; background: #f44336;" onclick="resetSelection()">↺ Reset Selection</button>
        </div>
        
        <div class="loading" id="loading">
            <div class="spinner"></div>
            <p>Scanning card...</p>
        </div>
        
        <div id="results"></div>
    </div>

    <script>
        let canvas, ctx, img;
        let isDrawing = false;
        let startX, startY;
        let currentSelection = null;
        let imageData = null;
        let allContacts = [];
        
        const uploadArea = document.getElementById('uploadArea');
        const fileInput = document.getElementById('fileInput');
        const imageCanvas = document.getElementById('imageCanvas');
        const scanBtn = document.getElementById('scanBtn');
        const resetBtn = document.getElementById('resetBtn');
        const loading = document.getElementById('loading');
        const instructions = document.getElementById('instructions');
        const results = document.getElementById('results');
        
        canvas = imageCanvas;
        ctx = canvas.getContext('2d');
        
        uploadArea.addEventListener('click', () => fileInput.click());
        fileInput.addEventListener('change', (e) => {
            if (e.target.files.length > 0) handleFile(e.target.files[0]);
        });
        
        uploadArea.addEventListener('dragover', (e) => {
            e.preventDefault();
            uploadArea.style.backgroundColor = '#e8f5e9';
        });
        uploadArea.addEventListener('dragleave', () => {
            uploadArea.style.backgroundColor = '';
        });
        uploadArea.addEventListener('drop', (e) => {
            e.preventDefault();
            uploadArea.style.backgroundColor = '';
            if (e.dataTransfer.files.length > 0) handleFile(e.dataTransfer.files[0]);
        });
        
        function handleFile(file) {
            if (!file.type.startsWith('image/')) {
                alert('Please select an image file');
                return;
            }
            
            const reader = new FileReader();
            reader.onload = (e) => {
                imageData = e.target.result;
                img = new Image();
                img.onload = () => {
                    const maxWidth = 900;
                    let width = img.width;
                    let height = img.height;
                    
                    if (width > maxWidth) {
                        height = (height * maxWidth) / width;
                        width = maxWidth;
                    }
                    
                    canvas.width = width;
                    canvas.height = height;
                    
                    ctx.drawImage(img, 0, 0, width, height);
                    canvas.style.display = 'block';
                    instructions.style.display = 'block';
                    currentSelection = null;
                    scanBtn.style.display = 'none';
                    resetBtn.style.display = 'none';
                };
                img.src = e.target.result;
            };
            reader.readAsDataURL(file);
        }
        
        canvas.addEventListener('mousedown', (e) => {
            const rect = canvas.getBoundingClientRect();
            startX = e.clientX - rect.left;
            startY = e.clientY - rect.top;
            isDrawing = true;
        });
        
        canvas.addEventListener('mousemove', (e) => {
            if (!isDrawing) return;
            
            const rect = canvas.getBoundingClientRect();
            const currentX = e.clientX - rect.left;
            const currentY = e.clientY - rect.top;
            
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            
            ctx.strokeStyle = '#2196F3';
            ctx.lineWidth = 3;
            ctx.strokeRect(startX, startY, currentX - startX, currentY - startY);
        });
        
        canvas.addEventListener('mouseup', (e) => {
            if (!isDrawing) return;
            
            const rect = canvas.getBoundingClientRect();
            const endX = e.clientX - rect.left;
            const endY = e.clientY - rect.top;
            
            const x = Math.min(startX, endX);
            const y = Math.min(startY, endY);
            const width = Math.abs(endX - startX);
            const height = Math.abs(endY - startY);
            
            if (width > 20 && height > 20) {
                const scaleX = img.width / canvas.width;
                const scaleY = img.height / canvas.height;
                
                currentSelection = {
                    x: Math.floor(x * scaleX),
                    y: Math.floor(y * scaleY),
                    width: Math.floor(width * scaleX),
                    height: Math.floor(height * scaleY)
                };
                
                ctx.strokeStyle = '#4CAF50';
                ctx.lineWidth = 3;
                ctx.strokeRect(x, y, width, height);
                
                scanBtn.style.display = 'inline-block';
                resetBtn.style.display = 'inline-block';
            }
            
            isDrawing = false;
        });
        
        function resetSelection() {
            currentSelection = null;
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            scanBtn.style.display = 'none';
            resetBtn.style.display = 'none';
        }
        
        async function scanSelection() {
            if (!currentSelection || !imageData) return;
            
            loading.style.display = 'block';
            scanBtn.disabled = true;
            
            try {
                const response = await fetch('/crop_and_scan', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        image: imageData,
                        crop: currentSelection
                    })
                });
                
                const data = await response.json();
                
                if (data.success) {
                    allContacts.push(data.contact);
                    displayResults();
                    resetSelection();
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
        
        function displayResults() {
            let html = '<h2 style="color: #333; margin: 30px 0 20px;">📋 Scanned Contacts</h2>';
            
            allContacts.forEach((contact, idx) => {
                html += `<div class="contact-card">
                    <h3>Contact ${idx + 1}</h3>
                    <div class="info-item">
                        <div class="info-label">Name:</div>
                        <div>${contact.name}</div>
                    </div>`;
                
                if (contact.emails && contact.emails.length > 0) {
                    html += `<div class="info-item">
                                <div class="info-label">Email(s):</div>
                                <div>${contact.emails.map(e => '📧 ' + e).join('<br>')}</div>
                             </div>`;
                }
                
                if (contact.phones && contact.phones.length > 0) {
                    html += `<div class="info-item">
                                <div class="info-label">Phone(s):</div>
                                <div>${contact.phones.map(p => '📞 ' + p).join('<br>')}</div>
                             </div>`;
                }
                
                html += `<button class="download-btn" onclick="downloadVCard(${idx})">💾 Download vCard</button>
                    </div>`;
            });
            
            results.innerHTML = html;
        }
        
        async function downloadVCard(idx) {
            const contact = allContacts[idx];
            if (!contact) return;
            
            try {
                const response = await fetch('/download', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ contact: contact })
                });
                
                const blob = await response.blob();
                const url = window.URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = `${contact.name}.vcf`;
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
    print("🚀 Business Card Scanner - Crop & Scan Mode")
    print("="*60)
    print("\n📱 Open your browser and go to:")
    print("\n   http://localhost:5000\n")
    print("="*60)
    print("\nPress Ctrl+C to stop\n")
    
    app.run(debug=True, port=5000, use_reloader=False)