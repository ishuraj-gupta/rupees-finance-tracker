package com.istaron.rupeesfinance.nativeapp.ui.viewmodel

import android.app.Application
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.istaron.rupeesfinance.nativeapp.data.model.AiPlanItem
import com.istaron.rupeesfinance.nativeapp.data.model.AnalyticsData
import com.istaron.rupeesfinance.nativeapp.data.model.BudgetItem
import com.istaron.rupeesfinance.nativeapp.data.model.CaptchaChallenge
import com.istaron.rupeesfinance.nativeapp.data.model.DashboardStats
import com.istaron.rupeesfinance.nativeapp.data.model.ImportRowItem
import com.istaron.rupeesfinance.nativeapp.data.model.InvoiceItem
import com.istaron.rupeesfinance.nativeapp.data.model.IouItem
import com.istaron.rupeesfinance.nativeapp.data.model.LoanEmiResult
import com.istaron.rupeesfinance.nativeapp.data.model.PendingOtpFlow
import com.istaron.rupeesfinance.nativeapp.data.model.PlanCardItem
import com.istaron.rupeesfinance.nativeapp.data.model.RecurringRuleItem
import com.istaron.rupeesfinance.nativeapp.data.model.ReportsSummaryData
import com.istaron.rupeesfinance.nativeapp.data.model.SavingsGoalItem
import com.istaron.rupeesfinance.nativeapp.data.model.SessionDevice
import com.istaron.rupeesfinance.nativeapp.data.model.TransactionItem
import com.istaron.rupeesfinance.nativeapp.data.model.UserProfile
import com.istaron.rupeesfinance.nativeapp.data.remote.FinanceApiClient
import com.istaron.rupeesfinance.nativeapp.data.repository.FinanceRepository
import com.istaron.rupeesfinance.nativeapp.data.repository.RegisterOutcome
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.format.DateTimeFormatter

data class MainUiState(
    val checkingSession: Boolean = true,
    val user: UserProfile? = null,
    val googleConfigured: Boolean = true,
    val captcha: CaptchaChallenge = CaptchaChallenge(enabled = true),
    val pendingOtp: PendingOtpFlow? = null,
    val authLoading: Boolean = false,
    val authError: String? = null,
    val dashboardLoading: Boolean = false,
    val stats: DashboardStats = DashboardStats(),
    val transactions: List<TransactionItem> = emptyList(),
    val importPreviewRows: List<ImportRowItem> = emptyList(),
    val importLoading: Boolean = false,
    val analytics: AnalyticsData = AnalyticsData(),
    val analyticsPeriod: String = "monthly",
    val analyticsFuture: Boolean = false,
    val budgets: List<BudgetItem> = emptyList(),
    val goals: List<SavingsGoalItem> = emptyList(),
    val ious: List<IouItem> = emptyList(),
    val recurringRules: List<RecurringRuleItem> = emptyList(),
    val aiPlans: List<AiPlanItem> = emptyList(),
    val aiLoading: Boolean = false,
    val emiResult: LoanEmiResult? = null,
    val currencyResult: String? = null,
    val reports: ReportsSummaryData = ReportsSummaryData(),
    val plans: List<PlanCardItem> = emptyList(),
    val invoices: List<InvoiceItem> = emptyList(),
    val promoMessage: String? = null,
    val sessions: List<SessionDevice> = emptyList(),
    val message: String? = null,
)

class MainViewModel(app: Application) : AndroidViewModel(app) {
    private val repo = FinanceRepository(FinanceApiClient(app))

    private val _ui = MutableStateFlow(MainUiState())
    val ui: StateFlow<MainUiState> = _ui.asStateFlow()

    init {
        bootstrap()
    }

    fun googleLoginUrl(intent: String = "login"): String = repo.googleLoginUrl(intent)

    fun bootstrap() {
        viewModelScope.launch {
            _ui.update { it.copy(checkingSession = true, authError = null) }
            val gOk = async { repo.isGoogleAuthConfigured() }
            val session = repo.checkSession().getOrNull()
            val googleConfigured = gOk.await()
            if (session != null) {
                _ui.update { it.copy(checkingSession = false, user = session, googleConfigured = googleConfigured) }
                refreshAll()
            } else {
                _ui.update { it.copy(checkingSession = false, user = null, googleConfigured = googleConfigured) }
                refreshCaptcha()
            }
        }
    }

    fun refreshCaptcha() {
        viewModelScope.launch {
            repo.fetchCaptcha().onSuccess { ch -> _ui.update { it.copy(captcha = ch) } }
        }
    }

    fun handleGoogleAuthCallback(uri: Uri) {
        val err = uri.getQueryParameter("error")
        if (!err.isNullOrBlank()) {
            _ui.update { it.copy(authLoading = false, authError = "Google sign-in: ${err.replace('_', ' ')}") }
            return
        }
        val code = uri.getQueryParameter("code") ?: return
        viewModelScope.launch {
            _ui.update { it.copy(authLoading = true, authError = null) }
            repo.exchangeGoogleMobileCode(code)
                .onSuccess { user ->
                    _ui.update { it.copy(authLoading = false, user = user, authError = null, pendingOtp = null) }
                    refreshAll()
                }
                .onFailure { e ->
                    _ui.update { it.copy(authLoading = false, authError = e.message ?: "Google sign-in failed.") }
                }
        }
    }

    fun login(identifier: String, password: String, captchaAnswer: String) {
        if (identifier.isBlank() || password.isBlank()) {
            _ui.update { it.copy(authError = "Email/username and password are required.") }
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(authLoading = true, authError = null) }
            repo.login(identifier, password, _ui.value.captcha.captchaToken, captchaAnswer)
                .onSuccess { user ->
                    _ui.update { it.copy(authLoading = false, user = user, authError = null) }
                    refreshAll()
                }
                .onFailure { err ->
                    _ui.update { it.copy(authLoading = false, authError = err.message ?: "Sign in failed") }
                    refreshCaptcha()
                }
        }
    }

    fun register(username: String, email: String, password: String, captchaAnswer: String) {
        if (username.isBlank() || email.isBlank() || password.isBlank()) {
            _ui.update { it.copy(authError = "Username, email, and password are required.") }
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(authLoading = true, authError = null) }
            repo.registerSmart(username, email, password, _ui.value.captcha.captchaToken, captchaAnswer)
                .onSuccess { outcome ->
                    when (outcome) {
                        is RegisterOutcome.Authenticated -> {
                            _ui.update { it.copy(authLoading = false, user = outcome.user, pendingOtp = null, authError = null) }
                            refreshAll()
                        }
                        is RegisterOutcome.NeedsOtp -> {
                            _ui.update { it.copy(authLoading = false, pendingOtp = outcome.flow, authError = null) }
                        }
                    }
                }
                .onFailure { err ->
                    _ui.update { it.copy(authLoading = false, authError = err.message ?: "Registration failed") }
                    refreshCaptcha()
                }
        }
    }

    fun verifyRegisterOtp(otp: String) {
        val flow = _ui.value.pendingOtp ?: return
        viewModelScope.launch {
            _ui.update { it.copy(authLoading = true, authError = null) }
            repo.verifyRegisterOtp(flow, otp)
                .onSuccess { user ->
                    _ui.update { it.copy(authLoading = false, user = user, pendingOtp = null) }
                    refreshAll()
                }
                .onFailure { err ->
                    _ui.update { it.copy(authLoading = false, authError = err.message ?: "OTP verification failed") }
                }
        }
    }

    fun resendRegisterOtp() {
        val flow = _ui.value.pendingOtp ?: return
        viewModelScope.launch {
            repo.resendOtp(flow.flowToken)
                .onSuccess { msg -> _ui.update { it.copy(message = msg) } }
                .onFailure { err -> _ui.update { it.copy(authError = err.message) } }
        }
    }

    fun cancelOtpFlow() {
        _ui.update { it.copy(pendingOtp = null, authError = null) }
        refreshCaptcha()
    }

    fun logout() {
        viewModelScope.launch {
            repo.logout()
            _ui.update { MainUiState(checkingSession = false, user = null, googleConfigured = it.googleConfigured) }
            refreshCaptcha()
        }
    }

    fun refreshAll() {
        viewModelScope.launch {
            _ui.update { it.copy(dashboardLoading = true) }
            val month = LocalDate.now().format(DateTimeFormatter.ofPattern("yyyy-MM"))
            val statsD = async { repo.fetchStats() }
            val txsD = async { repo.fetchTransactions(150) }
            val analyticsD = async { repo.fetchAnalytics(_ui.value.analyticsPeriod, _ui.value.analyticsFuture) }
            val budgetsD = async { repo.fetchBudgets(month) }
            val goalsD = async { repo.fetchSavingsGoals() }
            val iousD = async { repo.fetchIous() }
            val recD = async { repo.fetchRecurringRules() }
            val aiD = async { repo.fetchAiPlans() }
            val repD = async { repo.fetchReportsSummary(_ui.value.reports.selectedFy) }
            val plansD = async { repo.fetchPlans() }
            val invD = async { repo.fetchBillingHistory() }
            val sessD = async { repo.fetchSessions() }
            val meD = async { repo.checkSession() }

            _ui.update { s ->
                s.copy(
                    dashboardLoading = false,
                    user = meD.await().getOrNull() ?: s.user,
                    stats = statsD.await().getOrDefault(s.stats),
                    transactions = txsD.await().getOrDefault(s.transactions),
                    analytics = analyticsD.await().getOrDefault(s.analytics),
                    budgets = budgetsD.await().getOrDefault(s.budgets),
                    goals = goalsD.await().getOrDefault(s.goals),
                    ious = iousD.await().getOrDefault(s.ious),
                    recurringRules = recD.await().getOrDefault(s.recurringRules),
                    aiPlans = aiD.await().getOrDefault(s.aiPlans),
                    reports = repD.await().getOrDefault(s.reports),
                    plans = plansD.await().getOrDefault(s.plans),
                    invoices = invD.await().getOrDefault(s.invoices),
                    sessions = sessD.await().getOrDefault(s.sessions),
                )
            }
        }
    }

    fun setAnalyticsOptions(period: String, includeFuture: Boolean) {
        _ui.update { it.copy(analyticsPeriod = period, analyticsFuture = includeFuture) }
        viewModelScope.launch {
            repo.fetchAnalytics(period, includeFuture).onSuccess { data ->
                _ui.update { it.copy(analytics = data) }
            }
        }
    }

    fun addTransaction(type: String, amountText: String, category: String, date: String, description: String) {
        val amount = amountText.toDoubleOrNull()
        if (amount == null || amount <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid amount greater than 0.") }
            return
        }
        val cleanDate = date.trim().ifBlank { LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE) }
        viewModelScope.launch {
            repo.addTransaction(type, amount, category, cleanDate, description)
                .onSuccess {
                    _ui.update { it.copy(message = "Transaction saved.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message ?: "Failed to save.") } }
        }
    }

    fun updateTransaction(id: Int, type: String, amountText: String, category: String, date: String, description: String) {
        val amount = amountText.toDoubleOrNull()
        if (amount == null || amount <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid amount greater than 0.") }
            return
        }
        viewModelScope.launch {
            repo.updateTransaction(id, type, amount, category, date.trim(), description)
                .onSuccess {
                    _ui.update { it.copy(message = "Transaction updated.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message ?: "Update failed.") } }
        }
    }

    fun deleteTransaction(id: Int) {
        viewModelScope.launch {
            repo.deleteTransaction(id)
                .onSuccess {
                    _ui.update { it.copy(message = "Transaction deleted.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun previewImportUri(uri: Uri, fileName: String) {
        viewModelScope.launch {
            _ui.update { it.copy(importLoading = true) }
            val bytes = withContext(Dispatchers.IO) {
                getApplication<Application>().contentResolver.openInputStream(uri)?.use { it.readBytes() }
            }
            if (bytes == null) {
                _ui.update { it.copy(importLoading = false, message = "Unable to open selected file.") }
                return@launch
            }
            repo.previewStatementImport(fileName, bytes)
                .onSuccess { rows ->
                    _ui.update { it.copy(importLoading = false, importPreviewRows = rows) }
                }
                .onFailure { err ->
                    _ui.update { it.copy(importLoading = false, message = err.message ?: "Statement parse failed.") }
                }
        }
    }

    fun toggleImportRow(idx: Int) {
        _ui.update { s ->
            val updated = s.importPreviewRows.mapIndexed { i, r -> if (i == idx) r.copy(selected = !r.selected) else r }
            s.copy(importPreviewRows = updated)
        }
    }

    fun commitImport() {
        val rows = _ui.value.importPreviewRows
        if (rows.none { it.selected }) return
        viewModelScope.launch {
            _ui.update { it.copy(importLoading = true) }
            repo.commitStatementImport(rows)
                .onSuccess { count ->
                    _ui.update { it.copy(importLoading = false, importPreviewRows = emptyList(), message = "Imported $count transactions.") }
                    refreshAll()
                }
                .onFailure { err ->
                    _ui.update { it.copy(importLoading = false, message = err.message ?: "Import failed.") }
                }
        }
    }

    fun clearImportPreview() {
        _ui.update { it.copy(importPreviewRows = emptyList()) }
    }

    fun setupQuickBudget(incomeText: String, savingsPctText: String) {
        val income = incomeText.toDoubleOrNull()
        val pct = savingsPctText.toIntOrNull() ?: 20
        if (income == null || income <= 0.0) {
            _ui.update { it.copy(message = "Enter a positive monthly income.") }
            return
        }
        val month = LocalDate.now().format(DateTimeFormatter.ofPattern("yyyy-MM"))
        viewModelScope.launch {
            repo.createQuickBudget(month, income, pct.coerceIn(0, 80))
                .onSuccess {
                    _ui.update { it.copy(message = "Monthly budget plan created.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun updateBudgetCategory(category: String, limitText: String) {
        val limit = limitText.toDoubleOrNull() ?: return
        val month = LocalDate.now().format(DateTimeFormatter.ofPattern("yyyy-MM"))
        viewModelScope.launch {
            repo.updateBudgetCategory(month, category, limit)
                .onSuccess {
                    _ui.update { it.copy(message = "Updated $category limit.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun generateAiBudget(incomeText: String, fixedText: String, varText: String, pctText: String, goalText: String) {
        val inc = incomeText.toDoubleOrNull() ?: 0.0
        val fix = fixedText.toDoubleOrNull() ?: 0.0
        val vari = varText.toDoubleOrNull() ?: 0.0
        val pct = pctText.toDoubleOrNull() ?: 20.0
        viewModelScope.launch {
            _ui.update { it.copy(aiLoading = true) }
            repo.generateAiBudget(inc, fix, vari, pct, goalText)
                .onSuccess {
                    _ui.update { it.copy(aiLoading = false, message = "AI budget plan generated!") }
                    refreshAll()
                }
                .onFailure { err ->
                    _ui.update { it.copy(aiLoading = false, message = err.message) }
                }
        }
    }

    fun applyAiPlan(planUid: String) {
        viewModelScope.launch {
            repo.applyAiBudget(planUid)
                .onSuccess {
                    _ui.update { it.copy(message = "AI plan applied to this month's budget.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun createRecurringRule(type: String, amountText: String, category: String, description: String, frequency: String) {
        val amt = amountText.toDoubleOrNull()
        if (amt == null || amt <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid recurring amount.") }
            return
        }
        viewModelScope.launch {
            repo.createRecurringRule(type, amt, category, description, frequency)
                .onSuccess {
                    _ui.update { it.copy(message = "Recurring schedule added.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun toggleRecurringRule(ruleUid: String) {
        viewModelScope.launch {
            repo.toggleRecurringRule(ruleUid)
                .onSuccess { refreshAll() }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun deleteRecurringRule(ruleUid: String) {
        viewModelScope.launch {
            repo.deleteRecurringRule(ruleUid)
                .onSuccess {
                    _ui.update { it.copy(message = "Recurring schedule removed.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun createGoal(name: String, targetText: String, targetDate: String) {
        val target = targetText.toDoubleOrNull()
        if (name.isBlank() || target == null || target <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid goal name and target amount.") }
            return
        }
        viewModelScope.launch {
            repo.createSavingsGoal(name, target, targetDate.ifBlank { null })
                .onSuccess {
                    _ui.update { it.copy(message = "Savings goal created.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun addGoalEntry(goalUid: String, amountText: String, entryType: String = "contribution") {
        val amt = amountText.toDoubleOrNull()
        if (amt == null || amt <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid amount.") }
            return
        }
        viewModelScope.launch {
            repo.addGoalEntry(goalUid, amt, entryType)
                .onSuccess {
                    _ui.update { it.copy(message = if (entryType == "withdrawal") "Withdrawal recorded." else "Contribution added.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun createIou(direction: String, name: String, email: String, amountText: String, repaymentDate: String) {
        val amt = amountText.toDoubleOrNull()
        if (name.isBlank() || email.isBlank() || amt == null || amt <= 0.0) {
            _ui.update { it.copy(message = "Enter counterparty name, email, and amount.") }
            return
        }
        viewModelScope.launch {
            repo.createIou(direction, name, email, amt, repaymentDate.ifBlank { null })
                .onSuccess {
                    _ui.update { it.copy(message = "IOU recorded & verification email queued.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun addIouRepayment(iouUid: String, amountText: String) {
        val amt = amountText.toDoubleOrNull() ?: return
        viewModelScope.launch {
            repo.addIouRepayment(iouUid, amt)
                .onSuccess {
                    _ui.update { it.copy(message = "Repayment recorded.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun resendIouVerification(iouUid: String) {
        viewModelScope.launch {
            repo.resendIouVerification(iouUid)
                .onSuccess { msg -> _ui.update { it.copy(message = msg) } }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun calculateLoanEmi(principalText: String, rateText: String, yearsText: String) {
        val p = principalText.toDoubleOrNull() ?: 0.0
        val r = rateText.toDoubleOrNull() ?: 0.0
        val y = yearsText.toIntOrNull() ?: 0
        viewModelScope.launch {
            repo.calculateEmi(p, r, y)
                .onSuccess { res -> _ui.update { it.copy(emiResult = res) } }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun convertCurrency(amountText: String, from: String, to: String) {
        val amt = amountText.toDoubleOrNull() ?: 0.0
        viewModelScope.launch {
            repo.convertCurrency(amt, from, to)
                .onSuccess { (res, rate) ->
                    _ui.update { it.copy(currencyResult = "$amt $from = ${"%.2f".format(res)} $to (Rate: ${"%.4f".format(rate)})") }
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun loadReportsFy(fy: String) {
        viewModelScope.launch {
            repo.fetchReportsSummary(fy).onSuccess { rep -> _ui.update { it.copy(reports = rep) } }
        }
    }

    fun validatePromoCode(code: String, provider: String) {
        if (code.isBlank()) {
            _ui.update { it.copy(promoMessage = "Enter a promo code first.") }
            return
        }
        val currency = if (provider == "stripe") "USD" else "INR"
        viewModelScope.launch {
            repo.validatePromoCode(code, currency)
                .onSuccess { msg -> _ui.update { it.copy(promoMessage = msg) } }
                .onFailure { err -> _ui.update { it.copy(promoMessage = err.message) } }
        }
    }

    fun activateFreePlan() {
        viewModelScope.launch {
            repo.activateFreePlan()
                .onSuccess {
                    _ui.update { it.copy(message = "Free plan activated.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun checkoutPlan(planId: String, provider: String, promoCode: String, onCheckoutUrl: (String) -> Unit) {
        viewModelScope.launch {
            repo.createCheckoutUrl(planId, provider, promoCode)
                .onSuccess { result ->
                    if (result.startsWith("http")) {
                        onCheckoutUrl(result)
                    } else {
                        _ui.update { it.copy(message = result) }
                    }
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun revokeSession(sessionUid: String) {
        viewModelScope.launch {
            repo.revokeSession(sessionUid)
                .onSuccess {
                    _ui.update { it.copy(message = "Session signed out.") }
                    refreshAll()
                }
                .onFailure { err -> _ui.update { it.copy(message = err.message) } }
        }
    }

    fun clearMessage() {
        _ui.update { it.copy(message = null) }
    }
}
