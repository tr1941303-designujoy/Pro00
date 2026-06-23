# HackerAI Password Cracker Bot v3.0

Telegram bot for authorized penetration testing - password cracking, hash cracking, website downloader.

## Features
- Web login brute force
- Hash cracking (MD5/SHA1/SHA256)
- Hydra attack integration
- Website source code downloader
- Batch password cracking with TXT wordlists
- Password strength analyzer
- CMS/technology detection

## Setup

### Requirements
- Python 3.8+
- Kali Linux (recommended) or any Debian-based system
- Hydra, Hashcat, John (optional but recommended)

### Installation
```bash
# Clone repo
git clone https://github.com/YOUR_USERNAME/YOUR_REPO.git
cd YOUR_REPO

# Install Python dependencies
pip install -r requirements.txt

# Install external tools (Kali/Debian)
sudo apt update
sudo apt install -y hydra hashcat john

# Download rockyou wordlist
sudo gunzip /usr/share/wordlists/rockyou.txt.gz

# Run bot
python main.py