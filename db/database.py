"""SQLAlchemy engine and session management"""
import os
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine

db = SQLAlchemy()


@event.listens_for(Engine, 'connect')
def _set_sqlite_pragma(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith('sqlite3'):
        cursor = dbapi_connection.cursor()
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA synchronous=NORMAL')
        cursor.execute('PRAGMA busy_timeout=5000')
        cursor.close()


def resolve_database_uri(app_config) -> str:
    """Resolve database URI from DATABASE_URL env or USER_DATA_DIR SQLite file."""
    explicit = (app_config.get('DATABASE_URL') or os.getenv('DATABASE_URL') or '').strip()
    if explicit:
        if explicit.startswith('postgres://'):
            explicit = 'postgresql://' + explicit[len('postgres://'):]
        if explicit.startswith('postgresql://'):
            try:
                import psycopg  # noqa: F401
                explicit = 'postgresql+psycopg://' + explicit[len('postgresql://'):]
            except ImportError:
                pass
        return explicit

    data_dir = app_config.get('USER_DATA_DIR', 'user_data')
    os.makedirs(data_dir, exist_ok=True)
    db_path = os.path.abspath(os.path.join(data_dir, 'rupees_finance.db'))
    return f"sqlite:///{db_path}"


def init_db(app):
    """Initialize SQLAlchemy and apply safe schema migrations."""
    uri = resolve_database_uri(app.config)
    app.config['SQLALCHEMY_DATABASE_URI'] = uri
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    if uri.startswith('sqlite:///'):
        env = (app.config.get('ENVIRONMENT') or 'development').strip().lower()
        if env == 'production' and not app.config.get('TESTING'):
            app.logger.critical(
                'PERSISTENCE RISK: Running in production with SQLite (%s). '
                'Configure durable PostgreSQL via DATABASE_URL so user financial records survive redeploys.',
                uri,
            )
        sqlite_opts = {
            'connect_args': {'check_same_thread': False},
        }
        if ':memory:' not in uri:
            sqlite_opts.update({
                'pool_size': int(os.getenv('DB_POOL_SIZE', '16')),
                'max_overflow': int(os.getenv('DB_MAX_OVERFLOW', '16')),
                'pool_timeout': int(os.getenv('DB_POOL_TIMEOUT', '10')),
                'pool_recycle': 1800,
            })
        app.config.setdefault('SQLALCHEMY_ENGINE_OPTIONS', sqlite_opts)
    else:
        app.config.setdefault('SQLALCHEMY_ENGINE_OPTIONS', {
            'pool_pre_ping': True,
            'pool_recycle': int(os.getenv('DB_POOL_RECYCLE', '280')),
            'pool_size': int(os.getenv('DB_POOL_SIZE', '10')),
            'max_overflow': int(os.getenv('DB_MAX_OVERFLOW', '20')),
            'pool_timeout': int(os.getenv('DB_POOL_TIMEOUT', '10')),
        })

    db.init_app(app)

    with app.app_context():
        from db.migrations import run_migrations
        run_migrations(app)


def get_session():
    return db.session
