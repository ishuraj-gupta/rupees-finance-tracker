const CURRENCY_SYMBOLS = {
    INR: '₹', USD: '$', EUR: '€', GBP: '£',
    AED: 'د.إ', SGD: 'S$', CAD: 'C$', AUD: 'A$', JPY: '¥'
};

async function loadExchangeRates() {
    try {
        const { ok, data } = await apiFetch('/api/currency/rates');
        if (ok && data.rates) displayExchangeRates(data.rates);
    } catch (e) {
        console.error('Error loading exchange rates:', e);
    }
}

function displayExchangeRates(rates) {
    const container = document.getElementById('exchangeRates');
    if (!container || !rates) return;
    const currencies = ['USD', 'EUR', 'GBP', 'AED', 'SGD', 'CAD', 'AUD', 'JPY'];
    container.innerHTML = currencies
        .filter(c => rates[c])
        .map(c => {
            const rate = rates[c];
            const sym = CURRENCY_SYMBOLS[c] || '';
            return `
                <div class="rate-card">
                    <div>
                        <div class="rate-code">${c}</div>
                        <div class="rate-sub" dir="ltr"><bdi>${sym}</bdi>1 = ₹${rate.toFixed(2)}</div>
                    </div>
                    <div class="rate-inr">₹${rate.toFixed(2)}</div>
                </div>`;
        }).join('');
}

function setQuickTargetCurrency(code) {
    const fromEl = document.getElementById('fromCurrency');
    const toEl = document.getElementById('toCurrency');
    if (!toEl) return;
    if (fromEl && fromEl.value === code) {
        fromEl.value = code === 'INR' ? 'USD' : 'INR';
    }
    toEl.value = code;
    convertCurrency();
}

function swapCurrencies() {
    const fromEl = document.getElementById('fromCurrency');
    const toEl = document.getElementById('toCurrency');
    [fromEl.value, toEl.value] = [toEl.value, fromEl.value];
    convertCurrency();
}

async function convertCurrency() {
    const amount = parseFloat(document.getElementById('convertAmount').value);
    const fromCurrency = document.getElementById('fromCurrency').value;
    const toCurrency = document.getElementById('toCurrency').value;

    if (!amount || amount <= 0) { showNotification('Enter a valid amount.', 'error'); return; }
    if (fromCurrency === toCurrency) { showNotification('Choose two different currencies.', 'error'); return; }

    const { ok, data } = await apiFetch('/api/currency/convert', {
        method: 'POST',
        body: JSON.stringify({ amount, from_currency: fromCurrency, to_currency: toCurrency })
    });

    const resultEl = document.getElementById('resultText');
    const rateEl = document.getElementById('rateText');
    if (ok && data.success) {
        const fromSym = CURRENCY_SYMBOLS[fromCurrency] || '';
        const toSym = CURRENCY_SYMBOLS[toCurrency] || '';
        resultEl.textContent = `${fromSym}${amount.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${fromCurrency} = ${toSym}${Number(data.converted.amount).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${toCurrency}`;
        rateEl.textContent = `1 ${fromCurrency} = ${Number(data.rate).toFixed(4)} ${toCurrency}`;
        resultEl.style.color = 'var(--color-success)';
        showNotification('Conversion updated.');
    } else {
        resultEl.textContent = data.error || 'Conversion failed';
        resultEl.style.color = 'var(--color-danger)';
        rateEl.textContent = '';
    }
}
