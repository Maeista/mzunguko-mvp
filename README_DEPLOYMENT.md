# Mzunguko WhatsApp MVP — Deployment Guide (Ubuntu + systemd + Nginx + SSL)

This guide walks you through deploying the FastAPI + SQLite MVP behind HTTPS for Meta WhatsApp Cloud API webhooks.  It assumes you have Ubuntu 22.04 or later on a VPS, a domain name pointing to your server, and valid WhatsApp Cloud API credentials.

## 0. Prerequisites

* **Ubuntu 22.04+** server with root access.
* A **domain name** with an A record pointing to your server.
* Open ports **80** and **443** on your firewall (and optionally **22** for SSH).
* WhatsApp Cloud API credentials:
  * `WHATSAPP_ACCESS_TOKEN` – a long‑lived token from Meta
  * `WHATSAPP_PHONE_NUMBER_ID` – your business phone number ID
  * `WHATSAPP_VERIFY_TOKEN` – a random string you choose; must match what you configure in Meta

## 1. Upload and unpack the app

Copy the project ZIP (this repository) to your server, then run:

```bash
sudo mkdir -p /opt/mzunguko
sudo unzip -o mzunguko_mvp_final.zip -d /opt/mzunguko
sudo chown -R $USER:$USER /opt/mzunguko
cd /opt/mzunguko
```

The directory should now contain:

* `mzunguko_app/main.py` – the FastAPI app
* `requirements.txt` – Python dependencies
* `.env.example` – sample environment variables
* `README_DEPLOYMENT.md` – this guide
* `README.md` – general overview

## 2. Create a Python virtual environment

Install Python and venv if needed:

```bash
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip

cd /opt/mzunguko
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 3. Configure environment variables

Copy the example env file and edit it:

```bash
cp .env.example .env
nano .env
```

Set these variables (minimum required):

```ini
WHATSAPP_ACCESS_TOKEN=YOUR_LONG_LIVED_TOKEN
WHATSAPP_PHONE_NUMBER_ID=YOUR_PHONE_ID
WHATSAPP_VERIFY_TOKEN=YOUR_VERIFY_TOKEN

SUPERADMIN_PHONE=+27xxxxxxxxx
SUPERADMIN_NAME=Super_Admin

MZ_DB_PATH=/opt/mzunguko/mzunguko.db
ENABLE_RATE_LIMITING=true
DEBUG=false
```

If you wish to enable signature verification or hashed phone numbers, you can add:

```ini
# Optional
WHATSAPP_APP_SECRET=YOUR_APP_SECRET
POPI_SALT=your_secret_salt
```

## 4. Test locally (optional)

Start the app manually to ensure it runs:

```bash
source venv/bin/activate
uvicorn mzunguko_app.main:app --host 127.0.0.1 --port 8000
```

From another terminal, call the health endpoint:

```bash
curl -i http://127.0.0.1:8000/health
```

Stop the server with Ctrl+C.

## 5. Create a systemd service

Create a service unit at `/etc/systemd/system/mzunguko.service`:

```ini
[Unit]
Description=Mzunguko WhatsApp MVP (FastAPI)
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/mzunguko
EnvironmentFile=/opt/mzunguko/.env
ExecStart=/opt/mzunguko/venv/bin/uvicorn mzunguko_app.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=2

# Basic hardening
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=true

[Install]
WantedBy=multi-user.target
```

Reload systemd, enable, and start the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable mzunguko
sudo systemctl start mzunguko
sudo systemctl status mzunguko --no-pager
```

Use `journalctl -u mzunguko -n 200 --no-pager` to view logs.

## 6. Set up Nginx as a reverse proxy

Install and configure Nginx:

```bash
sudo apt-get install -y nginx
```

Create a new site configuration at `/etc/nginx/sites-available/mzunguko` (replace `YOUR_DOMAIN`):

```nginx
server {
    listen 80;
    server_name YOUR_DOMAIN;

    location / {
        proxy_pass http://127.0.0.1:8000/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Enable the site and reload Nginx:

```bash
sudo ln -s /etc/nginx/sites-available/mzunguko /etc/nginx/sites-enabled/mzunguko
sudo nginx -t
sudo systemctl reload nginx
```

## 7. Obtain SSL certificates with Certbot

Install Certbot and request a certificate for your domain (replace `YOUR_DOMAIN` with your actual domain):

```bash
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d YOUR_DOMAIN --non-interactive --agree-tos -m your-email@example.com
```

Certbot will automatically configure Nginx to redirect HTTP to HTTPS.

Test the secured health endpoint:

```bash
curl -i https://YOUR_DOMAIN/health
```

## 8. Configure the WhatsApp webhook

In the Facebook/Meta developer console, set your webhook URL to:

```
https://YOUR_DOMAIN/whatsapp/webhook
```

Use your `WHATSAPP_VERIFY_TOKEN` value to complete the verification step.  The updated app handles both `hub.*` and legacy parameter names automatically.

## 9. Deployment verification checklist

1. **Service status**: `sudo systemctl status mzunguko` shows `active (running)`.
2. **Health endpoint**: `curl -i https://YOUR_DOMAIN/health` returns HTTP 200.
3. **Webhook verification**: Meta’s verification callback succeeds.
4. **Registration**: Send `REGISTER Jane trader` to the business number and get a confirmation reply.
5. **HELP command**: `HELP` returns the list of commands appropriate for the user’s role.
6. **Wallet flow**: Test `REQUEST WALLET`, staff approval, and `BAL`.
7. **Vouchers**: Issue and redeem using `VOUCHER ISSUE`, `VOUCHER LIST`, `VOUCHER REDEEM`.
8. **Cash operations**: As a digital agent, test `CASH IN` and `CASH OUT`.
9. **Receipts**: Conduct a `CASH SALE` and confirm both trader and consenting buyer receive a receipt.
10. **POPI training**: Staff should complete `POPI START` → `QUESTIONS` → `ANSWER` and verify compliance.
11. **Rate limiting**: Ensure more than 10 commands per minute triggers a rate‑limit response.
12. **Logs**: Check `journalctl -u mzunguko` for any unexpected errors.

## 10. Troubleshooting

| Problem | Possible Causes | Solution |
|--------|-----------------|---------|
| **403 on webhook verification** | Wrong verify token, mismatched query params | Ensure `.env` `WHATSAPP_VERIFY_TOKEN` matches the value entered in the Meta console.  Test with `curl "https://YOUR_DOMAIN/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=YOUR_TOKEN&hub.challenge=123"` – it should return `123`. |
| **No WhatsApp replies** | Invalid access token or phone number ID; unconfigured business account | Double‑check `WHATSAPP_ACCESS_TOKEN` and `WHATSAPP_PHONE_NUMBER_ID`; verify the business number is properly connected and approved in the Meta dashboard. |
| **502 Bad Gateway from Nginx** | App isn’t running or crashed | Check `sudo systemctl status mzunguko` and `journalctl -u mzunguko -n 50`.  Resolve any Python exceptions or incorrect environment variables. |
| **SQLite locking errors** | Concurrent writes, slow disk | WAL mode and busy timeout are enabled by default.  If locks persist, ensure there’s only one instance of the app accessing the database and that it resides on a local disk. |

