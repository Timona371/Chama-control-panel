# Chama control panel Project

A decentralized savings and lending platform that combines:
- A Solidity smart contract (`src/Stockvel.sol`) for member management, savings, and installment loans
- A Flask backend (`app.py`) that reads on-chain data and exposes APIs
- M-Pesa Daraja STK Push integration for payment collection
- A simple web dashboard (`templates/` + `static/`)

## What This Project Does
- Manages Stockvel membership with voting and activation flow
- Tracks deposits, withdrawals, and account status on-chain
- Supports peer-funded loans with installment repayment and default checks
- Provides backend APIs for dashboard data and M-Pesa transactions
- Stores M-Pesa transaction state in SQLite (`instance/stokvel.db`)

## Tech Stack
- Solidity `^0.8.28`
- Python (Flask, Flask-SQLAlchemy, Flask-SocketIO, Web3.py, Requests)
- SQLite
- Safaricom Daraja API (Sandbox/Live)

## Repository Structure
- `app.py`: Main backend server (run this file)
- `src/Stockvel.sol`: Main smart contract source
- `script/Deploy.s.sol`: Foundry deploy script for local/Anvil deployment
- `Stokvel.json`: Contract ABI consumed by backend
- `templates/index.html`: Dashboard UI
- `static/app.js`: Frontend logic
- `instance/`: SQLite database folder

## Prerequisites
- Python 3.10+
- Foundry (`forge`) and Anvil (for local chain deployment/testing)
- A deployed `Stokvel` contract address
- RPC URL for the target chain (for local use: `http://127.0.0.1:8545`)
- Daraja credentials (for STK Push features)

## Quick Start
1. Create and activate a virtual environment.
```bash
python3 -m venv .venv
source .venv/bin/activate
```

2. Install dependencies.
```bash
pip install flask flask-sqlalchemy flask-socketio web3 python-dotenv requests google-generativeai
```

3. Create `.env` in project root.
```env
SECRET_KEY=dev-secret
CHAIN_URL=http://127.0.0.1:8545
CONTRACT_ADDRESS=0xYourDeployedContractAddress
GEMINI_API_KEY=

DARAJA_ENV=sandbox
DARAJA_CONSUMER_KEY=your_consumer_key
DARAJA_CONSUMER_SECRET=your_consumer_secret
DARAJA_SHORTCODE=174379
DARAJA_PASSKEY=your_lipa_na_mpesa_passkey
DARAJA_CALLBACK_URL=https://your-public-https-domain/api/mpesa/callback
```

4. Run the backend.
```bash
python app.py
```

5. Open:
- `http://127.0.0.1:5000`

## Local Anvil Deployment (Recommended for Dev)
If your dashboard `Contract Snapshot` shows `-`, first deploy a local contract and set `CONTRACT_ADDRESS`.

1. Start Anvil:
```bash
anvil --host 127.0.0.1 --port 8545 --chain-id 31337
```

2. Deploy with Foundry script:
```bash
forge script script/Deploy.s.sol:DeployStokvel \
  --rpc-url http://127.0.0.1:8545 \
  --private-key <ANVIL_PRIVATE_KEY> \
  --broadcast
```

3. Copy the deployed address from command output and put it in `.env`:
```env
CONTRACT_ADDRESS=0xYourNewDeployedAddress
```

4. Restart the Flask backend after any `.env` change:
```bash
python app.py
```

5. Refresh the dashboard and click `Refresh Snapshot`.

## MetaMask Localhost Setup
For MetaMask + Anvil:
- RPC URL: `http://127.0.0.1:8545`
- Chain ID: `31337`
- Currency Symbol: `ETH`
- Import one Anvil test private key into MetaMask

## Important Daraja Callback Requirement
`DARAJA_CALLBACK_URL` must be a **public HTTPS URL**.

Invalid examples:
- `http://127.0.0.1:5000/api/mpesa/callback`
- `http://localhost:5000/api/mpesa/callback`

For local development, use a tunnel:
```bash
ngrok http 5000
```
Then set:
```env
DARAJA_CALLBACK_URL=https://<your-ngrok-domain>/api/mpesa/callback
```

## Core API Endpoints
- `GET /api/club-info`
- `GET /api/member-info/<address>`
- `GET /api/open-loans`
- `GET /api/my-loans/<address>`
- `GET /api/loan-details/<loan_id>`
- `POST /api/gemini-insight`
- `GET /api/mpesa/config`
- `POST /api/mpesa/stk-push`
- `POST /api/mpesa/stk-query`
- `POST /api/mpesa/callback`
- `GET /api/mpesa/transactions`

## Smart Contract Functions (High Level)
Main functions available in `src/Stockvel.sol` include:
- `applyToJoin`, `voteOnApplicant`, `activateMembership`
- `deposit`, `withdraw`, `closeAccount`
- `requestLoan`, `fundLoan`, `makeMonthlyPayment`, `checkLoanDefault`
- View functions such as `getMember`, `getLoan`, `getInstallment`, `getTotalLoans`

## Troubleshooting
- `502` on `/api/mpesa/stk-push`:
  - Check backend logs for Daraja upstream error details.
  - Common causes: DNS/network issues, invalid Daraja credentials, invalid callback URL.
- `400.002.02 Invalid CallBackURL`:
  - Use a public HTTPS callback URL, not localhost/127.0.0.1.
- `Daraja config missing`:
  - Confirm required `DARAJA_*` values exist in `.env`.
- Contract call failures:
  - Verify `CHAIN_URL`, `CONTRACT_ADDRESS`, and ABI in `Stokvel.json`.
- `Contract Snapshot` shows `-`:
  - Confirm Anvil is running on `127.0.0.1:8545`.
  - Confirm `CONTRACT_ADDRESS` is not zero address (`0x000...000`).
  - Confirm backend is restarted after `.env` updates.
  - Check `GET /api/contract-info` and `GET /api/club-info` for clear error messages.

## Notes
- This repository currently contains an additional nested folder `stockvel-project/` with older duplicates. The active backend used in this workspace is root `app.py`.
