"""Currency data models"""
from dataclasses import dataclass
from typing import Dict

@dataclass
class Currency:
    """Currency model"""
    code: str
    symbol: str
    rate_to_inr: float

@dataclass
class ExchangeRate:
    """Exchange rate model"""
    base_currency: str
    rates: Dict[str, float]
    symbols: Dict[str, str]
    last_updated: str

# Currency configuration
CURRENCY_RATES = {
    'INR': 1.0,
    'USD': 83.0,
    'EUR': 89.0,
    'GBP': 105.0,
    'AED': 22.6,
    'SGD': 61.5,
    'CAD': 60.8,
    'AUD': 54.5,
    'JPY': 0.55
}

CURRENCY_SYMBOLS = {
    'INR': '₹',
    'USD': '$',
    'EUR': '€',
    'GBP': '£',
    'AED': 'د.إ',
    'SGD': 'S$',
    'CAD': 'C$',
    'AUD': 'A$',
    'JPY': '¥'
}