"""Shared dependencies for the application"""
from flask import session, current_app
from core.finance_tracker import IndianFinanceTracker
from core.budget_manager import IndianBudgetPlanner


def get_user_tracker():
    """Get or create tracker for current user"""
    if 'username' not in session:
        return None
    data_dir = current_app.config.get('USER_DATA_DIR', 'user_data')
    return IndianFinanceTracker(session['username'], data_dir=data_dir)


def get_user_budget_planner():
    """Get or create budget planner for current user"""
    if 'username' not in session:
        return None
    data_dir = current_app.config.get('USER_DATA_DIR', 'user_data')
    return IndianBudgetPlanner(session['username'], data_dir=data_dir)


def get_current_user():
    """Get current user info"""
    if 'username' not in session:
        return None
    return {
        'username': session['username'],
        'user_id': session.get('user_id')
    }
