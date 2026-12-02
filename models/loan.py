"""Loan data models"""
from dataclasses import dataclass
from typing import Optional

@dataclass
class LoanDetails:
    """Loan details model"""
    principal: float
    annual_rate: float
    tenure_years: int
    bank: Optional[str] = None

@dataclass
class EMIDetails:
    """EMI calculation results"""
    emi: float
    total_payment: float
    total_interest: float
    principal: float
    interest_percentage: float
    tax_benefits: dict
    affordability_ratio: float

@dataclass
class AffordabilityResult:
    """Loan affordability result"""
    monthly_income: float
    existing_emis: float
    proposed_emi: float
    total_emi: float
    emi_ratio: float
    is_affordable: bool
    recommended_max_emi: float
    risk_level: str