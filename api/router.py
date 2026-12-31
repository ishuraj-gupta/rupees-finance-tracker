"""Main API router aggregating all endpoints"""
from flask import Blueprint
from api import (
    admin,
    ai_budget,
    announcements,
    auth,
    automation,
    budget,
    business,
    currency,
    iou,
    loan,
    savings,
    stats,
    subscription,
    transaction,
)

api_bp = Blueprint('api', __name__, url_prefix='/api')

api_bp.register_blueprint(auth.auth_bp)
api_bp.register_blueprint(transaction.transactions_bp)
api_bp.register_blueprint(stats.stats_bp)
api_bp.register_blueprint(currency.currency_bp)
api_bp.register_blueprint(budget.budget_bp)
api_bp.register_blueprint(loan.loan_bp)
api_bp.register_blueprint(subscription.subscription_bp)
api_bp.register_blueprint(ai_budget.ai_budget_bp)
api_bp.register_blueprint(automation.automation_bp)
api_bp.register_blueprint(announcements.announcements_bp)
api_bp.register_blueprint(savings.savings_bp)
api_bp.register_blueprint(iou.iou_bp)
api_bp.register_blueprint(admin.admin_bp)
api_bp.register_blueprint(business.business_bp)
