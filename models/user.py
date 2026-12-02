"""User data models"""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

@dataclass
class User:
    """User model"""
    username: str
    email: str
    user_id: str
    password_hash: str
    created_at: str
    last_login: Optional[str] = None
    
    @classmethod
    def from_dict(cls, username: str, data: dict):
        """Create User from dictionary"""
        return cls(
            username=username,
            email=data.get('email'),
            user_id=data.get('id'),
            password_hash=data.get('password'),
            created_at=data.get('created_at'),
            last_login=data.get('last_login')
        )
    
    def to_dict(self) -> dict:
        """Convert to dictionary"""
        return {
            'id': self.user_id,
            'email': self.email,
            'password': self.password_hash,
            'created_at': self.created_at,
            'last_login': self.last_login
        }