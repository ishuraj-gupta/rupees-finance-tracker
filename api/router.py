"""Main API router aggregating all endpoints"""
from flask import Blueprint
from api import auth, transaction, stats, currency, budget, loan

api_bp = Blueprint('api', __name__, url_prefix='/api')

# Register all route modules
api_bp.register_blueprint(auth.auth_bp)
api_bp.register_blueprint(transaction.transactions_bp)
api_bp.register_blueprint(stats.stats_bp)
api_bp.register_blueprint(currency.currency_bp)
api_bp.register_blueprint(budget.budget_bp)
api_bp.register_blueprint(loan.loan_bp)
