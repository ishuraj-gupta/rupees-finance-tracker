"""Logging middleware"""
import time
from flask import request, g
from functools import wraps

class LoggingMiddleware:
    """Middleware for request logging"""
    
    @staticmethod
    def log_request(f):
        """Decorator to log requests"""
        @wraps(f)
        def decorated_function(*args, **kwargs):
            start_time = time.time()
            
            # Log request
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {request.method} {request.path}")
            
            response = f(*args, **kwargs)
            
            # Log response time
            elapsed_time = time.time() - start_time
            print(f"  → Completed in {elapsed_time:.3f}s")
            
            return response
        return decorated_function