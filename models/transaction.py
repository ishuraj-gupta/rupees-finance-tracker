"""Transaction data models"""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from enum import Enum

class TransactionType(str, Enum):
    INCOME = "income"
    EXPENSE = "expense"

@dataclass
class Transaction:
    """Transaction model"""
    id: int
    type: str
    amount: float
    category: str
    date: str
    description: Optional[str]
    timestamp: str
    month: str
    year: str
    currency: str = "INR"
    gst_amount: Optional[float] = None
    gst_rate: Optional[float] = None
    
    @classmethod
    def from_dict(cls, data: dict):
        """Create Transaction from dictionary"""
        return cls(
            id=data.get('id'),
            type=data.get('type'),
            amount=data.get('amount'),
            category=data.get('category'),
            date=data.get('date'),
            description=data.get('description', ''),
            timestamp=data.get('timestamp'),
            month=data.get('month'),
            year=data.get('year'),
            currency=data.get('currency', 'INR'),
            gst_amount=data.get('gst_amount'),
            gst_rate=data.get('gst_rate')
        )
    
    def to_dict(self) -> dict:
        """Convert to dictionary"""
        return {
            'id': self.id,
            'type': self.type,
            'amount': self.amount,
            'category': self.category,
            'date': self.date,
            'description': self.description,
            'timestamp': self.timestamp,
            'month': self.month,
            'year': self.year,
            'currency': self.currency,
            'gst_amount': self.gst_amount,
            'gst_rate': self.gst_rate
        }