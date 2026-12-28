"""Customer-facing targeted announcements endpoints (zero admin data exposed)."""
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

from core.security import csrf_protect, get_json_dict
from db.database import db
from db.models import AnnouncementCampaign
from services.entitlement_service import EntitlementService, get_authenticated_user, require_auth

announcements_bp = Blueprint('announcements', __name__)


def _aware(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


@announcements_bp.route('/announcements/active', methods=['GET'])
@require_auth
def api_active_announcements():
    user = get_authenticated_user()
    ent = EntitlementService.resolve_user_entitlements(user)
    plan_id = ent.get('subscription_plan_id', 'free')
    now = datetime.now(timezone.utc)
    is_new = bool(user.created_at and _aware(user.created_at) >= now - timedelta(days=14))

    rows = AnnouncementCampaign.query.filter_by(status='published').order_by(AnnouncementCampaign.created_at.desc()).limit(20).all()
    items = []
    for c in rows:
        st, en = _aware(c.starts_at), _aware(c.ends_at)
        if st and st > now:
            continue
        if en and en < now:
            continue
        seg = (c.target_segment or 'all').lower()
        if seg == 'all' or seg == plan_id or (seg == 'new_users' and is_new):
            items.append({
                'campaign_uid': c.campaign_uid,
                'title': c.title,
                'body': c.body,
                'campaign_type': c.campaign_type,
                'image_url': c.image_url,
                'cta_label': c.cta_label,
                'cta_url': c.cta_url,
            })
    return jsonify({'success': True, 'announcements': items})


@announcements_bp.route('/announcements/<campaign_uid>/event', methods=['POST'])
@require_auth
@csrf_protect
def api_announcement_event(campaign_uid):
    c = AnnouncementCampaign.query.filter_by(campaign_uid=campaign_uid, status='published').first()
    if not c:
        return jsonify({'success': False, 'error': 'Announcement not found.'}), 404
    ev = str(get_json_dict().get('event') or '').lower()
    if ev == 'impression':
        c.impressions = int(c.impressions or 0) + 1
    elif ev == 'click':
        c.clicks = int(c.clicks or 0) + 1
    else:
        return jsonify({'success': False, 'error': 'Event must be impression or click.'}), 400
    db.session.commit()
    return jsonify({'success': True})
