const CURRENCY_SYMBOLS = {
    INR: '₹',
    USD: '$',
    EUR: '€',
    GBP: '£',
    AED: 'د.إ',
    SGD: 'S$',
    CAD: 'C$',
    AUD: 'A$',
    JPY: '¥'
};

async function loadExchangeRates() {
    try {
        const response = await fetch('/api/currency/rates');
        if (response.ok) {
            const data = await response.json();
            displayExchangeRates(data.rates);
        }
    } catch (error) {
        console.error('Error loading exchange rates:', error);
    }
}

function displayExchangeRates(rates) {
    const container = document.getElementById('exchangeRates');
    if (!container || !rates) return;

    const currencies = ['USD', 'EUR', 'GBP', 'AED', 'SGD', 'CAD', 'AUD', 'JPY'];
    let html = '';

    currencies.forEach(currency => {
        if (rates[currency]) {
            const rate = rates[currency];
            const symbol = CURRENCY_SYMBOLS[currency] || '';
            html += `
                <div class="rate-card">
                    <div>
                        <div class="rate-code">${currency}</div>
                        <div class="rate-sub" dir="ltr"><bdi>${symbol}</bdi>1 = ₹${rate.toFixed(2)}</div>
                    </div>
                    <div class="rate-inr">₹${rate.toFixed(2)}</div>
                </div>`;
        }
    });

    container.innerHTML = html;
}

function swapCurrencies() {
    const fromEl = document.getElementById('fromCurrency');
    const toEl = document.getElementById('toCurrency');
    const temp = fromEl.value;
    fromEl.value = toEl.value;
    toEl.value = temp;
}

async function convertCurrency() {
    const amount = parseFloat(document.getElementById('convertAmount').value);
    const fromCurrency = document.getElementById('fromCurrency').value;
    const toCurrency = document.getElementById('toCurrency').value;

    if (!amount || amount <= 0) {
        showNotification('Enter a valid amount.', 'error');
        return;
    }
    if (fromCurrency === toCurrency) {
        showNotification('Choose two different currencies.', 'error');
        return;
    }

    try {
        const response = await fetch('/api/currency/convert', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                amount: amount,
                from_currency: fromCurrency,
                to_currency: toCurrency
            })
        });
        const data = await response.json();

        const resultEl = document.getElementById('resultText');
        const rateEl = document.getElementById('rateText');

        if (response.ok && data.success) {
            const fromSym = CURRENCY_SYMBOLS[fromCurrency] || '';
            const toSym = CURRENCY_SYMBOLS[toCurrency] || '';
            const formattedOrig = amount.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
            const formattedConv = Number(data.converted.amount).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

            resultEl.textContent = `${fromSym}${formattedOrig} ${fromCurrency} = ${toSym}${formattedConv} ${toCurrency}`;
            rateEl.textContent = `1 ${fromCurrency} = ${Number(data.rate).toFixed(4)} ${toCurrency}`;
            resultEl.style.color = 'var(--color-success)';
            showNotification('Conversion updated.');
        } else {
            resultEl.textContent = data.error || 'Conversion failed';
            resultEl.style.color = 'var(--color-danger)';
            rateEl.textContent = '';
            showNotification(data.error || 'Error converting currency.', 'error');
        }
    } catch (error) {
        showNotification('Error converting currency.', 'error');
    }
}
