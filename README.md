# Mzunguko WhatsApp MVP (Phase 1)

> **Deployment:** For production deployment on Ubuntu (with systemd, Nginx and SSL), see [`README_DEPLOYMENT.md`](README_DEPLOYMENT.md).

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill in values
uvicorn mzunguko_app.main:app --host 0.0.0.0 --port 8000 --reload
```

## Webhook (Meta)
- Verification URL: GET /whatsapp/webhook
- Message webhook: POST /whatsapp/webhook

## Key commands
- REGISTER <name> trader | community_member
- HELP / WHOAMI
- REQUEST WALLET / WALLET APPROVE <user_id> (staff)
- VOUCHER LIST / VOUCHER REDEEM <code> / VOUCHER ISSUE ... (staff)
- CASH IN/OUT (digital_agent)
- ADDITEM / LISTSTOCK / SELL (trader)
- TRANSACTIONS / LOWSTOCK / SALES
