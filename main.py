"""Main entry point for Rupees Finance Tracker"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from finance_app import create_app

app = create_app()

if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    debug = os.getenv('FLASK_DEBUG', '0') == '1'
    print(f"Rupees Finance Tracker running on http://0.0.0.0:{port}")
    app.run(debug=debug, host='0.0.0.0', port=port)
