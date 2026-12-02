"""Budget data models"""
from dataclasses import dataclass
from typing import Dict, Optional

@dataclass
class Budget:
    """Budget model"""
    month_year: str
    categories: Dict[str, float]
    created_at: str
    total_budget: float
    
    @classmethod
    def from_dict(cls, month_year: str, data: dict):
        """Create Budget from dictionary"""
        return cls(
            month_year=month_year,
            categories=data.get('categories', {}),
            created_at=data.get('created_at'),
            total_budget=data.get('total_budget', 0)
        )
    
    def to_dict(self) -> dict:
        """Convert to dictionary"""
        return {
            'categories': self.categories,
            'created_at': self.created_at,
            'total_budget': self.total_budget
        }

@dataclass
class BudgetProgress:
    """Budget progress model"""
    month: str
    total_budget: float
    total_actual: float
    total_remaining: float
    total_percentage: float
    category_progress: Dict[str, dict]