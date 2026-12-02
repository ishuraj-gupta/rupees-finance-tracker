"""Utility functions for formatting and helpers"""
import locale

# Set locale for Indian Rupees formatting when supported by the OS
for _loc in ('en_IN.UTF-8', 'en_US.UTF-8', 'C.UTF-8', ''):
    try:
        locale.setlocale(locale.LC_ALL, _loc)
        break
    except locale.Error:
        continue


def format_rupees(amount):
    """Format amount as Indian Rupees with proper commas"""
    try:
        if amount >= 10000000:  # Crores
            crore = amount / 10000000
            return f"₹{crore:,.2f} Cr"
        elif amount >= 100000:  # Lakhs
            lakh = amount / 100000
            return f"₹{lakh:,.2f} L"
        else:
            return f"₹{amount:,.2f}"
    except Exception:
        return f"₹{amount}"


def format_compact(amount):
    """Compact formatting for charts"""
    if amount == 0:
        return "₹0"

    if abs(amount) >= 10000000:
        return f"₹{amount/10000000:.1f}Cr"
    elif abs(amount) >= 100000:
        return f"₹{amount/100000:.1f}L"
    elif abs(amount) >= 1000:
        return f"₹{amount/1000:.0f}K"
    else:
        return f"₹{int(amount)}"
