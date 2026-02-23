import json
import os
import re
import base64
from urllib.parse import urlparse
import requests
from flask import Flask, jsonify, render_template, request
from flask_sqlalchemy import SQLAlchemy
from flask_socketio import SocketIO
from web3 import Web3
from datetime import datetime
from dotenv import load_dotenv

try:
    import google.generativeai as genai
except ImportError:
    genai = None

# load config
load_dotenv()
app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv("SECRET_KEY", "a_super_secret_key_for_dev_only")
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///stokvel.db'
db = SQLAlchemy(app)
socketio = SocketIO(app)

def _env(name, default=None):
    value = os.getenv(name, default)
    if value is None:
        return None
    return value.strip()


CONTRACT_ADDRESS = _env("CONTRACT_ADDRESS", "YOUR_DEPLOYED_CONTRACT_ADDRESS")
GEMINI_API_KEY = _env("GEMINI_API_KEY")
CHAIN_URL = _env("CHAIN_URL")
DARAJA_ENV = (_env("DARAJA_ENV", "sandbox") or "sandbox").lower()
DARAJA_CONSUMER_KEY = _env("DARAJA_CONSUMER_KEY")
DARAJA_CONSUMER_SECRET = _env("DARAJA_CONSUMER_SECRET")
DARAJA_SHORTCODE = _env("DARAJA_SHORTCODE")
DARAJA_PASSKEY = _env("DARAJA_PASSKEY")
DARAJA_CALLBACK_URL = _env("DARAJA_CALLBACK_URL")


# web3 Setup
w3 = Web3(Web3.HTTPProvider(CHAIN_URL))
contract_abi = None
try:
    with open('Stokvel.json', 'r') as f:
        contract_abi = json.load(f)['abi']
except FileNotFoundError:
    print(
        "Error: Stokvel.json not found. Please place the contract ABI in the root folder."
    )
    exit()
except json.JSONDecodeError:
    print(
        "Error: Could not decode Stokvel.json. Please ensure it is a valid JSON file."
    )
    exit()

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"


def _contract_setup_error():
    if not CHAIN_URL:
        return "CHAIN_URL is missing in .env."
    if not CONTRACT_ADDRESS or CONTRACT_ADDRESS == "YOUR_DEPLOYED_CONTRACT_ADDRESS":
        return "CONTRACT_ADDRESS is missing in .env."
    if not Web3.is_address(CONTRACT_ADDRESS):
        return "CONTRACT_ADDRESS is invalid."
    if CONTRACT_ADDRESS.lower() == ZERO_ADDRESS:
        return (
            "CONTRACT_ADDRESS is set to the zero address. Deploy the contract and "
            "set the deployed address in .env."
        )
    return None


CONTRACT_SETUP_ERROR = _contract_setup_error()
if CONTRACT_SETUP_ERROR:
    print(f"Contract configuration warning: {CONTRACT_SETUP_ERROR}")
    CONTRACT_ADDRESS_CHECKSUM = CONTRACT_ADDRESS
    stokvel_contract = None
else:
    CONTRACT_ADDRESS_CHECKSUM = w3.to_checksum_address(CONTRACT_ADDRESS)
    stokvel_contract = w3.eth.contract(address=CONTRACT_ADDRESS_CHECKSUM, abi=contract_abi)


def _ensure_contract_ready(require_connection=True):
    if CONTRACT_SETUP_ERROR:
        return jsonify({'success': False, 'error': CONTRACT_SETUP_ERROR}), 500
    if require_connection and not w3.is_connected():
        return (
            jsonify(
                {
                    'success': False,
                    'error': (
                        f"Cannot connect to CHAIN_URL '{CHAIN_URL}'. "
                        "Ensure anvil is running and restart the backend after edits to .env."
                    ),
                }
            ),
            503,
        )
    return None

# gemini aI setup
if GEMINI_API_KEY and genai:
    genai.configure(api_key=GEMINI_API_KEY)
    model = genai.GenerativeModel('gemini-2.5-pro')
    print("Gemini AI Model Initialized.")
else:
    model = None
    print(
        "Warning: GEMINI_API_KEY not found in .env file. AI features will be disabled."
    )


# db model for agent rules
class AutoFundRule(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_address = db.Column(db.String(42), unique=True, nullable=False)
    max_fund_amount = db.Column(db.Float, nullable=False)
    min_savings_balance = db.Column(db.Float, nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class AutoRepayRule(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_address = db.Column(db.String(42), unique=True, nullable=False)
    is_active = db.Column(db.Boolean, default=True)


class MpesaTransaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    checkout_request_id = db.Column(db.String(120), unique=True, nullable=True)
    merchant_request_id = db.Column(db.String(120), nullable=True)
    phone_number = db.Column(db.String(20), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    account_reference = db.Column(db.String(100), nullable=False)
    transaction_desc = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='pending')
    result_code = db.Column(db.Integer, nullable=True)
    result_desc = db.Column(db.String(255), nullable=True)
    mpesa_receipt_number = db.Column(db.String(100), nullable=True)
    raw_request = db.Column(db.Text, nullable=True)
    raw_callback = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


def _daraja_base_url():
    if DARAJA_ENV == "live":
        return "https://api.safaricom.co.ke"
    return "https://sandbox.safaricom.co.ke"


def _normalize_phone(phone_number):
    digits = re.sub(r"\D", "", str(phone_number))
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    if digits.startswith("7") and len(digits) == 9:
        return "254" + digits
    if digits.startswith("254") and len(digits) == 12:
        return digits
    return None


def _daraja_timestamp():
    return datetime.now().strftime("%Y%m%d%H%M%S")


def _daraja_password(shortcode, passkey, timestamp):
    raw = f"{shortcode}{passkey}{timestamp}"
    return base64.b64encode(raw.encode("utf-8")).decode("utf-8")


def _daraja_enabled():
    return bool(
        DARAJA_CONSUMER_KEY
        and DARAJA_CONSUMER_SECRET
        and DARAJA_SHORTCODE
        and DARAJA_PASSKEY
        and DARAJA_CALLBACK_URL
    )


def _is_valid_callback_url(url):
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False

    if parsed.scheme != "https" or not parsed.netloc:
        return False

    host = (parsed.hostname or "").lower()
    invalid_hosts = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
    if host in invalid_hosts:
        return False

    return True


def _daraja_access_token():
    if not _daraja_enabled():
        raise ValueError("Daraja credentials missing from environment")

    token_url = (
        f"{_daraja_base_url()}/oauth/v1/generate?grant_type=client_credentials"
    )
    response = requests.get(
        token_url,
        auth=(DARAJA_CONSUMER_KEY, DARAJA_CONSUMER_SECRET),
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    access_token = payload.get("access_token")
    if not access_token:
        raise ValueError("No access token returned by Daraja")
    return access_token


def _format_upstream_request_error(exc, host):
    message = str(exc)
    lower = message.lower()

    if isinstance(exc, requests.exceptions.Timeout):
        return (
            f"Timeout while connecting to Daraja host '{host}'. "
            "Check internet connectivity and try again."
        )

    if isinstance(exc, requests.exceptions.SSLError):
        return (
            f"TLS/SSL error while connecting to Daraja host '{host}'. "
            "Check local TLS/certificate settings."
        )

    if isinstance(exc, requests.exceptions.ConnectionError):
        if "name or service not known" in lower or "temporary failure in name resolution" in lower:
            return (
                f"DNS resolution failed for Daraja host '{host}'. "
                "Check DNS/network settings."
            )
        return (
            f"Network connection to Daraja host '{host}' failed. "
            "Check firewall, VPN, or internet connectivity."
        )

    return f"Daraja upstream request failed for host '{host}': {message}"


def _parse_callback_metadata(callback_items):
    parsed = {}
    for item in callback_items or []:
        name = item.get("Name")
        value = item.get("Value")
        if name:
            parsed[name] = value
    return parsed


# api routes
@app.route('/api/club-info')
def get_club_info():
    guard = _ensure_contract_ready()
    if guard:
        return guard
    try:
        total_members = stokvel_contract.functions.totalMembers().call()
        creator_address = stokvel_contract.functions.creator().call()
        return jsonify(
            {
                'success': True,
                'totalMembers': total_members,
                'creatorAddress': creator_address,
            }
        )
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/member-info/<address>')
def get_member_info(address):
    guard = _ensure_contract_ready()
    if guard:
        return guard
    try:
        checksum_address = w3.to_checksum_address(address)

        if not w3.is_address(checksum_address):
            return jsonify({'success': False, 'error': 'Invalid address provided'}), 400

        member_data = stokvel_contract.functions.getMember(checksum_address).call()
        return jsonify(
            {
                'success': True,
                'data': {
                    'isActive': member_data[0],
                    'totalSavings': str(w3.from_wei(member_data[2], 'ether')),
                    'amountLentOut': str(w3.from_wei(member_data[3], 'ether')),
                    'amountLockedCollateral': str(w3.from_wei(member_data[4], 'ether')),
                    'availableSavings': str(w3.from_wei(member_data[5], 'ether')),
                },
            }
        )
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/contract-info')
def get_contract_info():
    guard = _ensure_contract_ready(require_connection=False)
    if guard:
        return guard
    return jsonify({'success': True, 'address': CONTRACT_ADDRESS_CHECKSUM, 'abi': contract_abi})


@app.route('/api/open-loans')
def get_open_loans():
    guard = _ensure_contract_ready()
    if guard:
        return guard
    try:
        total_loans = stokvel_contract.functions.getTotalLoans().call()
        open_loans = []
        for i in range(total_loans):
            loan_data = stokvel_contract.functions.getLoan(i).call()
            if not loan_data[5] and not loan_data[6] and loan_data[2] < loan_data[1]:
                open_loans.append(
                    {
                        'loanId': i,
                        'borrower': loan_data[0],
                        'amountRequested': str(w3.from_wei(loan_data[1], 'ether')),
                        'amountFunded': str(w3.from_wei(loan_data[2], 'ether')),
                    }
                )
        return jsonify({'success': True, 'data': open_loans})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/applicant-status/<applicant_address>/<voter_address>')
def get_applicant_status(applicant_address, voter_address):
    """Gets the detailed voting status and checks if the voter has already voted."""
    guard = _ensure_contract_ready()
    if guard:
        return guard
    try:
        # checksum both addresses
        checksum_applicant = w3.to_checksum_address(applicant_address)
        checksum_voter = w3.to_checksum_address(voter_address)

        if not w3.is_address(checksum_applicant) or not w3.is_address(checksum_voter):
            return jsonify({'success': False, 'error': 'Invalid address provided'}), 400

        status_data = stokvel_contract.functions.getApplicantVotingStatus(
            checksum_applicant
        ).call()

        is_approved = stokvel_contract.functions.isApplicantApproved(
            checksum_applicant
        ).call()

        member_has_voted = stokvel_contract.functions.hasMemberVoted(
            checksum_voter, checksum_applicant
        ).call()

        response_data = {
            'positiveVotes': status_data[0],
            'negativeVotes': status_data[1],
            'creatorVoted': status_data[2],
            'creatorVotePositive': status_data[3],
            'totalOtherMembers': status_data[4],
            'requiredVotes': status_data[5],
            'decisionMade': status_data[6],
            'isApproved': is_approved,
            'memberHasVoted': member_has_voted,
        }
        return jsonify({'success': True, 'data': response_data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/my-loans/<address>')
def get_my_loans(address):
    """Fetches all loans borrowed by a specific address."""
    guard = _ensure_contract_ready()
    if guard:
        return guard
    try:
        checksum_address = w3.to_checksum_address(address)
        if not w3.is_address(checksum_address):
            return jsonify({'success': False, 'error': 'Invalid address provided'}), 400

        total_loans = stokvel_contract.functions.getTotalLoans().call()
        my_loans = []
        for i in range(total_loans):
            # we only need to call getLoan once per loan
            loan_data = stokvel_contract.functions.getLoan(i).call()

            # check if the current user is the borrower of this loan
            if loan_data[0].lower() == checksum_address.lower():

                is_active = loan_data[5]
                next_installment_index = loan_data[7]
                is_paid_off = next_installment_index >= 12

                next_payment_due = 0
                next_payment_amount = 0

                # If the loan is active on-chain and not yet paid off,
                # then we  fetch its next installment details.
                if is_active and not is_paid_off:
                    installment_data = stokvel_contract.functions.getInstallment(
                        i, next_installment_index
                    ).call()
                    next_payment_due = installment_data[0]
                    next_payment_amount = installment_data[1]

                loan_details = {
                    'loanId': i,
                    'amountRequested': str(w3.from_wei(loan_data[1], 'ether')),
                    'isActive': is_active,
                    'isDefaulted': loan_data[6],
                    'isPaidOff': is_paid_off,
                    'nextInstallmentIndex': next_installment_index,
                    'nextPaymentDue': next_payment_due,
                    'nextPaymentAmount': str(w3.from_wei(next_payment_amount, 'ether')),
                }
                my_loans.append(loan_details)

        return jsonify({'success': True, 'data': my_loans})
    except Exception as e:
        print(f"Error in /api/my-loans: {e}")
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/loan-details/<int:loan_id>')
def get_loan_details(loan_id):
    """Fetches comprehensive details for a single loan, including all installments AND lenders."""
    guard = _ensure_contract_ready()
    if guard:
        return guard
    try:
        loan_data = stokvel_contract.functions.getLoan(loan_id).call()

        installments = []
        for i in range(12):
            inst_data = stokvel_contract.functions.getInstallment(loan_id, i).call()
            installments.append(
                {
                    'index': i,
                    'dueDateFormatted': datetime.fromtimestamp(inst_data[0]).strftime(
                        '%Y-%m-%d %H:%M'
                    ),
                    'amountDue': str(w3.from_wei(inst_data[1], 'ether')),
                    'lateFeesAccrued': str(w3.from_wei(inst_data[2], 'ether')),
                    'isPaid': inst_data[3],
                }
            )

        lenders = []
        lender_addresses = stokvel_contract.functions.getLenderList(loan_id).call()
        for address in lender_addresses:
            amount_lent = stokvel_contract.functions.getLenderAmount(
                loan_id, address
            ).call()
            lenders.append(
                {'address': address, 'amount': str(w3.from_wei(amount_lent, 'ether'))}
            )

        response_data = {
            'loanId': loan_id,
            'borrower': loan_data[0],
            'amountRequested': str(w3.from_wei(loan_data[1], 'ether')),
            'amountFunded': str(w3.from_wei(loan_data[2], 'ether')),
            'collateralLocked': str(w3.from_wei(loan_data[3], 'ether')),
            'totalInterest': str(w3.from_wei(loan_data[4], 'ether')),
            'isActive': loan_data[5],
            'isDefaulted': loan_data[6],
            'nextInstallmentIndex': loan_data[7],
            'createdAt': datetime.fromtimestamp(loan_data[8]).strftime(
                '%Y-%m-%d %H:%M'
            ),
            'installments': installments,
            'lenders': lenders,
        }
        return jsonify({'success': True, 'data': response_data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/gemini-insight', methods=['POST'])
def get_gemini_insight():
    if not model:
        return jsonify({'success': False, 'error': 'Gemini AI is not configured.'})
    user_data = request.json
    if not user_data:
        return jsonify({'success': False, 'error': 'No data provided.'})
    try:
        prompt = f"""You are a friendly financial assistant for a 'Stokvel' savings club. Analyze the user's data and provide a brief, helpful summary in Markdown. Do not give financial advice.
        User's Data: {json.dumps(user_data)}"""
        response = model.generate_content(prompt)
        return jsonify({'success': True, 'insight': response.text})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/agent/autofund', methods=['POST', 'GET'])
def manage_autofund_agent():
    if request.method == 'GET':
        address = request.args.get('address')
        if not address:
            return jsonify({'success': False, 'error': 'Address required.'}), 400
        rule = AutoFundRule.query.filter_by(user_address=address).first()
        if rule:
            return jsonify(
                {
                    'success': True,
                    'data': {
                        'max_fund_amount': rule.max_fund_amount,
                        'min_savings_balance': rule.min_savings_balance,
                        'is_active': rule.is_active,
                    },
                }
            )
        return jsonify({'success': False, 'error': 'No rule found'})

    data = request.json
    address = data.get('address')
    if not address:
        return jsonify({'success': False, 'error': 'Address required.'}), 400
    rule = AutoFundRule.query.filter_by(user_address=address).first()
    if not rule:
        rule = AutoFundRule(user_address=address)

    # get the raw values from the request payload
    max_fund_value = data.get('max_fund_amount')
    min_savings_value = data.get('min_savings_balance')

    # convert to float, defaulting to 0.0 if the value is an empty string or None
    rule.max_fund_amount = float(max_fund_value) if max_fund_value else 0.0
    rule.min_savings_balance = float(min_savings_value) if min_savings_value else 0.0

    rule.is_active = bool(data.get('is_active', False))

    db.session.add(rule)
    db.session.commit()
    socketio.emit('new_notification', {'message': 'Auto-Fund Agent settings saved!'})
    return jsonify({'success': True, 'message': 'Rule saved.'})


@app.route('/api/mpesa/config')
def get_mpesa_config():
    return jsonify(
        {
            'success': True,
            'data': {
                'enabled': _daraja_enabled(),
                'environment': DARAJA_ENV,
                'shortcode': DARAJA_SHORTCODE,
            },
        }
    )


@app.route('/api/mpesa/stk-push', methods=['POST'])
def mpesa_stk_push():
    data = request.get_json(silent=True) or {}
    phone_number = _normalize_phone(data.get('phoneNumber'))
    account_reference = (data.get('accountReference') or 'Chama Deposit').strip()
    transaction_desc = (data.get('transactionDesc') or 'Chama contribution').strip()

    try:
        amount = int(float(data.get('amount', 0)))
    except (TypeError, ValueError):
        amount = 0

    if not _daraja_enabled():
        return (
            jsonify(
                {
                    'success': False,
                    'error': 'Daraja config missing. Set credentials in .env',
                }
            ),
            500,
        )

    if not phone_number:
        return jsonify({'success': False, 'error': 'Invalid phone number'}), 400

    if amount <= 0:
        return jsonify({'success': False, 'error': 'Amount must be above 0'}), 400

    if not _is_valid_callback_url(DARAJA_CALLBACK_URL):
        return (
            jsonify(
                {
                    'success': False,
                    'error': (
                        "Invalid DARAJA_CALLBACK_URL. Use a public HTTPS URL "
                        "(not localhost/127.0.0.1)."
                    ),
                }
            ),
            400,
        )

    try:
        host = _daraja_base_url().replace("https://", "").replace("http://", "")
        token = _daraja_access_token()
        timestamp = _daraja_timestamp()
        password = _daraja_password(DARAJA_SHORTCODE, DARAJA_PASSKEY, timestamp)

        payload = {
            'BusinessShortCode': DARAJA_SHORTCODE,
            'Password': password,
            'Timestamp': timestamp,
            'TransactionType': 'CustomerPayBillOnline',
            'Amount': amount,
            'PartyA': phone_number,
            'PartyB': DARAJA_SHORTCODE,
            'PhoneNumber': phone_number,
            'CallBackURL': DARAJA_CALLBACK_URL,
            'AccountReference': account_reference,
            'TransactionDesc': transaction_desc,
        }

        response = requests.post(
            f"{_daraja_base_url()}/mpesa/stkpush/v1/processrequest",
            headers={'Authorization': f'Bearer {token}'},
            json=payload,
            timeout=30,
        )
        if not response.ok:
            app.logger.error(
                "Daraja STK push error. status=%s body=%s",
                response.status_code,
                response.text,
            )
            return (
                jsonify(
                    {
                        'success': False,
                        'error': (
                            f"Daraja STK push failed ({response.status_code}): "
                            f"{response.text}"
                        ),
                    }
                ),
                502,
            )
        daraja_response = response.json()

        checkout_request_id = daraja_response.get('CheckoutRequestID')
        merchant_request_id = daraja_response.get('MerchantRequestID')
        response_code = daraja_response.get('ResponseCode')
        if response_code == "0":
            transaction = MpesaTransaction(
                checkout_request_id=checkout_request_id,
                merchant_request_id=merchant_request_id,
                phone_number=phone_number,
                amount=amount,
                account_reference=account_reference,
                transaction_desc=transaction_desc,
                status='pending',
                raw_request=json.dumps(payload),
            )
            db.session.add(transaction)
            db.session.commit()

        return jsonify({'success': True, 'data': daraja_response})
    except requests.RequestException as exc:
        app.logger.exception("Daraja STK push request exception: %s", exc)
        return (
            jsonify(
                {
                    'success': False,
                    'error': _format_upstream_request_error(exc, host),
                }
            ),
            502,
        )
    except Exception as exc:
        app.logger.exception("Unexpected STK push error: %s", exc)
        return jsonify({'success': False, 'error': str(exc)}), 500


@app.route('/api/mpesa/stk-query', methods=['POST'])
def mpesa_stk_query():
    data = request.get_json(silent=True) or {}
    checkout_request_id = data.get('checkoutRequestID')

    if not checkout_request_id:
        return jsonify({'success': False, 'error': 'checkoutRequestID is required'}), 400

    if not _daraja_enabled():
        return (
            jsonify(
                {
                    'success': False,
                    'error': 'Daraja config missing. Set credentials in .env',
                }
            ),
            500,
        )

    try:
        host = _daraja_base_url().replace("https://", "").replace("http://", "")
        token = _daraja_access_token()
        timestamp = _daraja_timestamp()
        password = _daraja_password(DARAJA_SHORTCODE, DARAJA_PASSKEY, timestamp)

        payload = {
            'BusinessShortCode': DARAJA_SHORTCODE,
            'Password': password,
            'Timestamp': timestamp,
            'CheckoutRequestID': checkout_request_id,
        }
        response = requests.post(
            f"{_daraja_base_url()}/mpesa/stkpushquery/v1/query",
            headers={'Authorization': f'Bearer {token}'},
            json=payload,
            timeout=30,
        )
        if not response.ok:
            app.logger.error(
                "Daraja STK query error. status=%s body=%s",
                response.status_code,
                response.text,
            )
            return (
                jsonify(
                    {
                        'success': False,
                        'error': (
                            f"Daraja STK query failed ({response.status_code}): "
                            f"{response.text}"
                        ),
                    }
                ),
                502,
            )
        daraja_response = response.json()

        transaction = MpesaTransaction.query.filter_by(
            checkout_request_id=checkout_request_id
        ).first()
        if transaction:
            result_code = daraja_response.get('ResultCode')
            result_desc = daraja_response.get('ResultDesc')
            if result_code is not None:
                try:
                    transaction.result_code = int(result_code)
                except (TypeError, ValueError):
                    transaction.result_code = None
                transaction.result_desc = result_desc
                transaction.status = (
                    'success' if str(result_code) == '0' else transaction.status
                )
                db.session.commit()

        return jsonify({'success': True, 'data': daraja_response})
    except requests.RequestException as exc:
        app.logger.exception("Daraja STK query request exception: %s", exc)
        return (
            jsonify(
                {
                    'success': False,
                    'error': _format_upstream_request_error(exc, host),
                }
            ),
            502,
        )
    except Exception as exc:
        app.logger.exception("Unexpected STK query error: %s", exc)
        return jsonify({'success': False, 'error': str(exc)}), 500


@app.route('/api/mpesa/callback', methods=['POST'])
def mpesa_callback():
    callback_payload = request.get_json(silent=True) or {}
    callback_data = callback_payload.get('Body', {}).get('stkCallback', {})
    checkout_request_id = callback_data.get('CheckoutRequestID')
    merchant_request_id = callback_data.get('MerchantRequestID')
    result_code = callback_data.get('ResultCode')
    result_desc = callback_data.get('ResultDesc')
    callback_items = callback_data.get('CallbackMetadata', {}).get('Item', [])
    metadata = _parse_callback_metadata(callback_items)

    transaction = None
    if checkout_request_id:
        transaction = MpesaTransaction.query.filter_by(
            checkout_request_id=checkout_request_id
        ).first()

    if not transaction:
        transaction = MpesaTransaction(
            checkout_request_id=checkout_request_id,
            merchant_request_id=merchant_request_id,
            phone_number=str(metadata.get('PhoneNumber', 'unknown')),
            amount=float(metadata.get('Amount', 0)),
            account_reference='Callback',
            transaction_desc='M-Pesa callback transaction',
        )
        db.session.add(transaction)

    try:
        transaction.result_code = int(result_code) if result_code is not None else None
    except (TypeError, ValueError):
        transaction.result_code = None

    transaction.result_desc = result_desc
    transaction.status = 'success' if transaction.result_code == 0 else 'failed'
    transaction.mpesa_receipt_number = metadata.get('MpesaReceiptNumber')
    transaction.raw_callback = json.dumps(callback_payload)
    db.session.commit()

    socketio.emit(
        'new_notification',
        {
            'message': (
                f"M-Pesa payment update: {transaction.status.upper()} "
                f"for {transaction.phone_number}"
            )
        },
    )
    return jsonify({'ResultCode': 0, 'ResultDesc': 'Accepted'})


@app.route('/api/mpesa/transactions')
def mpesa_transactions():
    limit = request.args.get('limit', default=20, type=int)
    limit = max(1, min(limit, 100))
    rows = (
        MpesaTransaction.query.order_by(MpesaTransaction.created_at.desc())
        .limit(limit)
        .all()
    )
    data = []
    for tx in rows:
        data.append(
            {
                'id': tx.id,
                'checkoutRequestID': tx.checkout_request_id,
                'merchantRequestID': tx.merchant_request_id,
                'phoneNumber': tx.phone_number,
                'amount': tx.amount,
                'accountReference': tx.account_reference,
                'transactionDesc': tx.transaction_desc,
                'status': tx.status,
                'resultCode': tx.result_code,
                'resultDesc': tx.result_desc,
                'mpesaReceiptNumber': tx.mpesa_receipt_number,
                'createdAt': tx.created_at.isoformat() if tx.created_at else None,
            }
        )
    return jsonify({'success': True, 'data': data})


@app.route('/')
def home():
    return render_template('index.html')


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    # Default to localhost to keep browser context compatible with wallet extensions.
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "0").strip() == "1"
    socketio.run(
        app,
        host=host,
        port=port,
        debug=debug,
        allow_unsafe_werkzeug=debug,
    )
