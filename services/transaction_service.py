"""Transaction service"""
from datetime import datetime
from finance_app.dependencies import get_user_tracker


class TransactionService:
    """Service for transaction operations"""

    @staticmethod
    def get_tracker():
        """Get user's finance tracker"""
        return get_user_tracker()

    def add_transaction(self, data: dict) -> dict:
        """Add a new transaction"""
        tracker = self.get_tracker()
        if not tracker:
            return {'success': False, 'error': 'Not authenticated'}
        return tracker.add_transaction(data)

    def delete_transaction(self, transaction_id: int) -> dict:
        """Delete a transaction"""
        tracker = self.get_tracker()
        if not tracker:
            return {'success': False, 'error': 'Not authenticated'}
        return tracker.delete_transaction(transaction_id)

    def get_transactions(self, filters: dict = None) -> list:
        """Get filtered transactions"""
        tracker = self.get_tracker()
        if not tracker:
            return []
        return tracker.get_transactions(filters)

    def get_stats(self) -> dict:
        """Get financial statistics"""
        tracker = self.get_tracker()
        if not tracker:
            return {}
        return tracker.calculate_statistics()

    def get_monthly_data(self, months: int = 6) -> dict:
        """Get monthly data for charts"""
        tracker = self.get_tracker()
        if not tracker:
            return {'months': [], 'income': [], 'expense': [], 'savings': []}
        return tracker.get_monthly_data(months)

    def get_daily_data(self, days: int = 30) -> dict:
        """Get daily balance data"""
        tracker = self.get_tracker()
        if not tracker:
            return {'dates': [], 'balances': []}
        return tracker.get_daily_data(days)

    def export_data(self) -> dict:
        """Export all data"""
        tracker = self.get_tracker()
        if not tracker:
            return {}
        return {
            'transactions': tracker.transactions,
            'stats': tracker.calculate_statistics(),
            'export_date': datetime.now().isoformat(),
            'currency': 'INR'
        }

    def clear_data(self) -> dict:
        """Clear all data"""
        tracker = self.get_tracker()
        if not tracker:
            return {'success': False, 'error': 'Not authenticated'}
        tracker.transactions = []
        tracker.save_data()
        return {'success': True, 'message': 'All data cleared'}
