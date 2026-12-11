"""Currency service for multi-currency support with Decimal arithmetic."""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from core.finance_tracker import round_decimal, to_decimal
from models.currency import CURRENCY_RATES, CURRENCY_SYMBOLS


class CurrencyService:
    """Service for currency conversion operations"""

    def convert(self, amount: float, from_currency: str, to_currency: str) -> dict:
        """Convert between currencies using Decimal precision."""
        from_currency = (from_currency or '').strip().upper()
        to_currency = (to_currency or '').strip().upper()

        if from_currency not in CURRENCY_RATES or to_currency not in CURRENCY_RATES:
            return {'success': False, 'error': 'Invalid currency code'}

        try:
            amt_dec = to_decimal(amount)
        except ValueError:
            return {'success': False, 'error': 'Amount must be a finite number'}

        if amt_dec <= 0:
            return {'success': False, 'error': 'Amount must be greater than zero'}

        from_rate = Decimal(str(CURRENCY_RATES[from_currency]))
        to_rate = Decimal(str(CURRENCY_RATES[to_currency]))

        # Convert to INR base first, then to target currency
        amount_in_inr = amt_dec * from_rate
        converted_amount = amount_in_inr / to_rate
        exchange_rate = (from_rate / to_rate).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)

        return {
            'success': True,
            'original': {
                'amount': float(amt_dec),
                'currency': from_currency,
                'symbol': CURRENCY_SYMBOLS.get(from_currency, '')
            },
            'converted': {
                'amount': float(round_decimal(converted_amount, 2)),
                'currency': to_currency,
                'symbol': CURRENCY_SYMBOLS.get(to_currency, '')
            },
            'rate': float(exchange_rate),
        }

    def get_rates(self) -> dict:
        """Get all currency rates"""
        return {
            'rates': CURRENCY_RATES,
            'symbols': CURRENCY_SYMBOLS,
            'base_currency': 'INR',
            'last_updated': datetime.now(timezone.utc).isoformat()
        }
