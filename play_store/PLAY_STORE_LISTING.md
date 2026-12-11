# Google Play Store Listing & Compliance Package — Rupees Finance

## Store Metadata
- **App Name (<= 30 chars):** Rupees Finance — Money Manager
- **Short Description (<= 80 chars):** Track expenses, manage budgets, analyze savings, and plan your finances intelligently.
- **Package ID:** `com.istaron.rupeesfinance`
- **Category:** Finance
- **Privacy Policy URL:** `https://rupees-finance-tracker.onrender.com/privacy-policy`
- **Account Deletion URL:** `https://rupees-finance-tracker.onrender.com/account-deletion`
- **Support Email:** `ishurajgupta618@gmail.com`
- **Default Language:** English (India) — `en-IN`

## Full Store Description
Rupees Finance is a personal finance platform built for Indian households and professionals, with every ledger entry and report in Indian Rupees (₹).

### Core Financial Features (Free — $0/month)
- Record, edit, search, and categorize income and expenses in INR
- Track April–March Financial Year (FY) savings, monthly averages, savings rate, and estimated GST breakdowns
- Monthly budget targets and category allocation tracking
- Interactive 30-day running balance curves and category spending charts
- Loan EMI & Affordability calculators with Indian Section 24 & 80C estimates
- Live 9-currency converter to INR
- **JSON & DPDP Privacy Data Export:** Export your complete financial ledger, budgets, and profile records anytime from **Settings**

### Pro AI Planner ($6/month via Google Play Billing)
- Intelligent AI Daily, Weekly, and Monthly budget planning calibrated to your cash flow
- Personalized savings insights and overspending alerts

### Premium Automation ($19/month via Google Play Billing)
- Authorized RBI Account Aggregator (AA) handle registration & synchronization framework where supported by consenting FIUs
- Duplicate-safe transaction sync and automated audit logs
- (Rupees Finance never requests or stores banking passwords, UPI PINs, card CVVs, or bank/UPI transaction OTPs.)

### Security & Account Control
- Google Sign-In, Email OTP verification (single-use hashed codes), and human verification protection
- HTTPS-only API communication and encrypted credential storage
- Optional Android Biometric / Device Credential unlock
- Self-service in-app Account & Data Deletion inside Settings and at `https://rupees-finance-tracker.onrender.com/account-deletion` (Google Sign-In accounts can confirm deletion by typing `DELETE`)

---

## Google Play Subscriptions Setup (`com.istaron.rupeesfinance`)
Create two monthly subscription products in **Play Console -> Monetize -> Subscriptions**:
1. Product ID: `rupees_pro_monthly` — Monthly ($6/mo equivalent INR/USD pricing), verified server-side at `/api/subscription/verify-google-play`.
2. Product ID: `rupees_premium_monthly` — Monthly ($19/mo equivalent INR/USD pricing), verified server-side at `/api/subscription/verify-google-play`.

## Required Play Console Declarations & External Setup
1. **Service Account Verification**: Create a Google Cloud Service Account linked in Play Console (`API access`), grant `View financial data, orders, and cancellation survey responses`, download the JSON key, and set `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` on Render (`rupees-finance-tracker`).
2. **Firebase Cloud Messaging (Optional Push)**: Add Android app `com.istaron.rupeesfinance` in Firebase Console and drop `google-services.json` into `android/app/google-services.json` (gitignored).
3. **Upload Keystore Signing**: Generate a local release keystore outside Git (instructions in `play_store/SIGNING_AND_RELEASE.md`) and configure `android/keystore.properties` (gitignored).
4. **Data Safety & Financial Features Declaration**: Declare Personal Info (Name/Username, Email), Financial Info (user-entered income/expenses/budgets), App Activity, and Subscription status; mark data encrypted in transit (HTTPS) and confirm both in-app + web deletion paths.
