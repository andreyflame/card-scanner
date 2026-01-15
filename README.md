# Business Card Scanner

OCR-based business card scanner that extracts contact information and exports to vCard format.

## Features
- Web interface with drag-and-drop
- OCR text extraction (Tesseract)
- Supports Latin and Cyrillic text
- Extracts names, emails, phone numbers
- Export to vCard (.vcf) format

## Setup
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
brew install tesseract tesseract-lang
```

## Usage
```bash
python web_card_scanner.py
```
Open browser to http://localhost:5000

## Files
- `web_card_scanner.py` - Web interface (recommended)
- `card_scanner.py` - Command line version
