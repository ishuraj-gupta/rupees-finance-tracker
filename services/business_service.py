"""Business workspace profile & Indian GST registration helpers."""
import re

from db.database import db
from db.models import BusinessProfile, User

GSTIN_RE = re.compile(r'^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$')
PAN_RE = re.compile(r'^[A-Z]{5}[0-9]{4}[A-Z]{1}$')

INDIAN_GST_STATES = [
    {'code': '01', 'name': 'Jammu & Kashmir'},
    {'code': '02', 'name': 'Himachal Pradesh'},
    {'code': '03', 'name': 'Punjab'},
    {'code': '04', 'name': 'Chandigarh'},
    {'code': '05', 'name': 'Uttarakhand'},
    {'code': '06', 'name': 'Haryana'},
    {'code': '07', 'name': 'Delhi'},
    {'code': '08', 'name': 'Rajasthan'},
    {'code': '09', 'name': 'Uttar Pradesh'},
    {'code': '10', 'name': 'Bihar'},
    {'code': '11', 'name': 'Sikkim'},
    {'code': '12', 'name': 'Arunachal Pradesh'},
    {'code': '13', 'name': 'Nagaland'},
    {'code': '14', 'name': 'Manipur'},
    {'code': '15', 'name': 'Mizoram'},
    {'code': '16', 'name': 'Tripura'},
    {'code': '17', 'name': 'Meghalaya'},
    {'code': '18', 'name': 'Assam'},
    {'code': '19', 'name': 'West Bengal'},
    {'code': '20', 'name': 'Jharkhand'},
    {'code': '21', 'name': 'Odisha'},
    {'code': '22', 'name': 'Chhattisgarh'},
    {'code': '23', 'name': 'Madhya Pradesh'},
    {'code': '24', 'name': 'Gujarat'},
    {'code': '26', 'name': 'Dadra & Nagar Haveli and Daman & Diu'},
    {'code': '27', 'name': 'Maharashtra'},
    {'code': '29', 'name': 'Karnataka'},
    {'code': '30', 'name': 'Goa'},
    {'code': '31', 'name': 'Lakshadweep'},
    {'code': '32', 'name': 'Kerala'},
    {'code': '33', 'name': 'Tamil Nadu'},
    {'code': '34', 'name': 'Puducherry'},
    {'code': '35', 'name': 'Andaman & Nicobar Islands'},
    {'code': '36', 'name': 'Telangana'},
    {'code': '37', 'name': 'Andhra Pradesh'},
    {'code': '38', 'name': 'Ladakh'},
]
_STATE_BY_CODE = {s['code']: s['name'] for s in INDIAN_GST_STATES}


def _profile_to_dict(profile: BusinessProfile | None) -> dict:
    if not profile:
        return {
            'configured': False,
            'business_name': '',
            'legal_name': '',
            'gstin': '',
            'pan': '',
            'state_code': '',
            'state_name': '',
            'address': '',
            'email': '',
            'phone': '',
            'invoice_prefix': 'INV-',
            'next_invoice_number': 1,
        }
    return {
        'configured': bool(profile.business_name),
        'business_name': profile.business_name or '',
        'legal_name': profile.legal_name or '',
        'gstin': profile.gstin or '',
        'pan': profile.pan or '',
        'state_code': profile.state_code or '',
        'state_name': profile.state_name or '',
        'address': profile.address or '',
        'email': profile.email or '',
        'phone': profile.phone or '',
        'invoice_prefix': profile.invoice_prefix or 'INV-',
        'next_invoice_number': int(profile.next_invoice_number or 1),
    }


def get_business_profile(user: User) -> dict:
    profile = BusinessProfile.query.filter_by(user_id=user.id).first()
    return {
        'success': True,
        'profile': _profile_to_dict(profile),
        'states': INDIAN_GST_STATES,
    }


def save_business_profile(user: User, data: dict) -> dict:
    if not isinstance(data, dict):
        return {'success': False, 'error': 'Invalid request payload.'}

    business_name = str(data.get('business_name') or '').strip()[:160]
    if not business_name:
        return {'success': False, 'error': 'Business / Startup Name is required.'}

    legal_name = str(data.get('legal_name') or business_name).strip()[:160]
    gstin = str(data.get('gstin') or '').strip().upper()
    pan = str(data.get('pan') or '').strip().upper()
    state_code = str(data.get('state_code') or '').strip().zfill(2) if str(data.get('state_code') or '').strip() else ''

    if gstin and not GSTIN_RE.match(gstin):
        return {'success': False, 'error': 'Invalid GSTIN format (expected 15 characters, e.g. 27ABCDE1234F1Z5).'}
    if pan and not PAN_RE.match(pan):
        return {'success': False, 'error': 'Invalid PAN format (expected 10 characters, e.g. ABCDE1234F).'}
    if gstin and not pan:
        pan = gstin[2:12]
    if gstin and not state_code:
        state_code = gstin[:2]

    if state_code and state_code not in _STATE_BY_CODE:
        return {'success': False, 'error': 'Invalid Indian GST state code.'}
    state_name = _STATE_BY_CODE.get(state_code, str(data.get('state_name') or '').strip()[:80])

    invoice_prefix = re.sub(r'[^A-Za-z0-9/_-]', '', str(data.get('invoice_prefix') or 'INV-').strip())[:16] or 'INV-'
    address = str(data.get('address') or '').strip()[:300]
    email = str(data.get('email') or '').strip()[:255]
    phone = str(data.get('phone') or '').strip()[:32]

    profile = BusinessProfile.query.filter_by(user_id=user.id).first()
    if not profile:
        profile = BusinessProfile(user_id=user.id)
        db.session.add(profile)

    profile.business_name = business_name
    profile.legal_name = legal_name
    profile.gstin = gstin
    profile.pan = pan
    profile.state_code = state_code
    profile.state_name = state_name
    profile.address = address
    profile.email = email
    profile.phone = phone
    profile.invoice_prefix = invoice_prefix
    db.session.commit()

    return {
        'success': True,
        'profile': _profile_to_dict(profile),
    }
